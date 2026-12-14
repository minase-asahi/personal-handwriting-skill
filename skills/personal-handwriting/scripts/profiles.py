"""Immutable, portable handwriting profiles. Only validated glyphs enter a profile."""
from dataclasses import dataclass
from functools import lru_cache
import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import unicodedata

from PIL import Image
import mixed
import sdt
import typeset


FILES = ('ink.json', 'sdt.json.gz', 'mixed.json.gz')
MAX_BYTES = 16 * 1024 * 1024
BASE_SHA = '8c3b2abdf7f63bd87edd6dd82fd0a0390e892189a2a223a0ec32a609c3c18636'


def ordinary(path, directory=False):
    meta = path.lstat()
    link = getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ok = stat.S_ISDIR(meta.st_mode) if directory else stat.S_ISREG(meta.st_mode)
    if not ok or link or path.is_symlink() or (not directory and meta.st_size > MAX_BYTES):
        raise ValueError('字库路径应为普通目录或不超过 16 MiB 的普通文件。')
    return path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def valid_key(key):
    return isinstance(key, str) and (bool(re.fullmatch("[A-Za-z]+(?:'[A-Za-z]+)*", key))
        and len(key) <= 32 or len(key) == 1 and not key.isspace()
        and unicodedata.category(key)[0] not in 'CZ')


def clean_record(record):
    mark = typeset.decode(record)
    # Re-encode raw luminance only. Strip metadata, palettes, filenames and trailing data.
    png = io.BytesIO()
    Image.frombytes('L', mark.mask.size, mark.mask.tobytes()).save(png, 'PNG', optimize=True)
    return {'metrics': record['metrics'], 'png': base64.b64encode(png.getvalue()).decode('ascii')}


def checked(data, clean=False):
    if not isinstance(data, dict) or len(data) > 10000:
        raise ValueError('字形总数异常。')
    def process(group):
        if not isinstance(group, list) or not 1 <= len(group) <= 64:
            raise ValueError('单字写法数应在 1 到 64 之间。')
        if clean:
            return [clean_record(v) for v in group]
        for v in group:
            if not isinstance(v, dict) or set(v) != {'metrics', 'png'}:
                raise ValueError('存在未验证的字形字段。')
            typeset.decode(v)
        return group
    if not all(valid_key(k) for k in data):
        raise ValueError('仅支持单个可见字符或短英文单词。')
    return {k: process(v) for k, v in data.items()}


def merge(previous, added):
    def variants(key, values):
        combined = values + previous.get(key, [])
        distinct = {row['png']:row for row in reversed(combined)}
        if len(distinct) > 64:
            raise ValueError('单字超过 64 种写法，请筛选样本。')
        return list(reversed(distinct.values()))
    return previous | {key:variants(key, values) for key, values in added.items()}


@lru_cache(maxsize=1)
def standard():
    if digest(ordinary(mixed.MIXED_FILE).read_bytes()) != BASE_SHA:
        raise ValueError('通用符号包与程序不匹配。')
    return checked(mixed.mixed_glyphs())


@dataclass(frozen=True)
class Bank:
    direct: dict
    generated: dict
    extra: dict

    @property
    def generic(self):
        return standard()

    def source(self, token):
        if token in self.direct or mixed._narrow(token) in self.direct:
            return 'direct'
        if token in self.generated:
            return 'sdt'
        narrow = mixed._narrow(token)
        if narrow in self.extra:
            return 'supplement'
        return 'generic' if narrow in self.generic else 'missing'

    def marks(self, sequence):
        def options(key):
            provenance = self.source(key)
            if provenance == 'sdt':
                return (sdt.ModelMark(self.generated[key]),)
            if provenance == 'missing':
                raise ValueError('缺字 ' + key)
            pool = {'direct': self.direct, 'supplement': self.extra, 'generic': self.generic}[provenance]
            records = pool[key if key in pool else mixed._narrow(key)]
            return tuple(typeset.decode(entry) for entry in records)
        return {key:options(key) for key in dict.fromkeys(sequence) if not key.isspace()}

    def summary(self):
        keys = {k for k in self.direct if len(k) == 1}
        return {'direct': len(keys), 'words': len(self.direct) - len(keys),
                'variants': sum(map(len, self.direct.values())), 'sdt': len(self.generated),
                'generic': len(self.generic), 'supplement': len(self.extra),
                'characters': len(keys | self.generated.keys() | self.extra.keys() | self.generic.keys()),
                'complete': len(self.generated) == 6763 and len(self.generic) == 310}

    def payloads(self):
        content = {}
        if self.direct:
            content['ink.json'] = encode({'version': 1, 'glyphs': self.direct})
        if self.generated:
            lines = {c:[[coord for pt in line for coord in pt] for line in paths]
                     for c, paths in self.generated.items()}
            doc = {'format':'sdt-pen-v1', 'width': sdt.PEN, 'glyphs': lines}
            content['sdt.json.gz'] = gzip.compress(encode(doc), mtime=0)
        if self.extra:
            content['mixed.json.gz'] = gzip.compress(encode({'version':2, 'glyphs':self.extra}), mtime=0)
        return content


def manifest(bank, data):
    return {'version':1, 'summary':bank.summary(), 'base':BASE_SHA,
            'files':{k:digest(v) for k,v in data.items()}}


def save(bank, out):
    if not bank.direct and not bank.generated:
        raise ValueError('至少提供一份经过核对的亲笔字形或 SDT 字库。')
    files = bank.payloads()
    if any(len(v) > MAX_BYTES for v in files.values()):
        raise ValueError('个人字库过大，请减少单字变体。')
    out.mkdir(parents=True, exist_ok=False)
    for k,v in (files | {'manifest.json':encode(manifest(bank,files))}).items():
        with (out / k).open('xb') as target:
            target.write(v)
    return read(out).summary()


def read(folder):
    ordinary(folder, True)
    config = ordinary(folder / 'manifest.json')
    if config.stat().st_size > 4096:
        raise ValueError('字库清单过大。')
    doc = json.loads(config.read_bytes())
    names = doc.get('files') if isinstance(doc,dict) else None
    if not isinstance(names,dict) or not names or not set(names) <= set(FILES):
        raise ValueError('字库清单异常。')
    raw = {k:ordinary(folder/k).read_bytes() for k in names}
    if any(digest(v) != names[k] for k,v in raw.items()):
        raise ValueError('个人字库校验失败，文件可能不完整。')
    direct = checked(typeset.load(folder/FILES[0])) if FILES[0] in names else {}
    generated = sdt.load(folder/FILES[1], partial=True) if FILES[1] in names else {}
    extra = checked(mixed.mixed_glyphs(folder/FILES[2])) if FILES[2] in names else {}
    bank = Bank(direct, generated, extra)
    if not (direct or generated) or encode(manifest(bank, raw)) != encode(doc):
        raise ValueError('字库清单与内容不一致。')
    return bank


def legacy_bank(folder):
    """Migrate the private mixed-v2 assets without uploading the original directory."""
    assets = ordinary(folder/'assets', True)
    data = checked(typeset.load(ordinary(assets/'ink.json')), clean=True)
    if (assets/'daily.json').exists():
        data = merge(data, checked(typeset.load(ordinary(assets/'daily.json')), clean=True))
    legacy = (checked(mixed.mixed_glyphs(ordinary(assets/'mixed.json.gz')), clean=True)
              if (assets/'mixed.json.gz').exists() else {})
    paths = sdt.load(ordinary(assets/'sdt.json.gz')) if (assets/'sdt.json.gz').exists() else {}
    # Keep the mixed library as a fallback. Reviewed direct ink always wins.
    return Bank(data, paths, legacy)


def build(out, *, inks=(), extend=None, legacy=None, trajectories=None, omit='',
          replace='', remove=''):
    if extend and legacy:
        raise ValueError('请指定一种已有字库。')
    old = read(extend) if extend else legacy_bank(legacy) if legacy else Bank({}, {}, {})
    replacing, deleting = set(replace), set(remove)
    if replacing & deleting or (replacing | deleting) & set(omit):
        raise ValueError('同一字不能同时替换、删除或排除。')
    if (replacing | deleting) - old.direct.keys():
        raise ValueError('要替换或删除的字必须在旧库中有亲笔样本。')
    # Drop *all* old variants before merging. This never edits the source profile.
    dropped = replacing | deleting
    direct = {k:v for k,v in old.direct.items() if k not in dropped}
    for ink in inks:
        direct = merge(direct, checked(typeset.load(ordinary(ink)), clean=True))
    if replacing - direct.keys():
        raise ValueError('替换的每个字都必须有新采集的亲笔样本。')
    if deleting & direct.keys():
        raise ValueError('删除的字也出现在新样本中，如要纠错请改用 --replace。')
    paths = sdt.load(ordinary(trajectories), partial=True) if trajectories else {}
    generated = old.generated | paths
    if any(c not in direct or c not in generated for c in omit):
        raise ValueError('仅可排除已有 SDT 替代的亲笔汉字。')
    selected = {k:v for k,v in direct.items() if k not in omit}
    return save(Bank(selected, generated, old.extra), out)

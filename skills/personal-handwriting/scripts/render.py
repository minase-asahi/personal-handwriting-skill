"""Render exclusively from a validated profile. No models or network on this path."""
from collections import Counter
from pathlib import Path
import unicodedata

from PIL import Image, ImageOps

import ingest
import latin_layout
import profiles
import typeset


def read_text(path):
    return normalize_text(ingest.read_document(path))


def normalize_text(text):
    text = text.replace('\r\n','\n').replace('\r','\n')
    text = text.replace('\t','    ').replace('\u00a0',' ').replace('\u202f',' ')
    if len(text) > 12000 or any(
        c != '\n' and (unicodedata.category(c).startswith('C') or
                      (c.isspace() and c not in ' 　')) for c in text
    ):
        raise ValueError('正文含不支持的控制符或超过 12000 字，请检查或分段。')
    return text


def _evidence(bank, key):
    source = bank.source(key)
    if source in ('direct','word_model'):
        return True
    if source in ('sdt','supplement'):
        trained = getattr(bank, 'trained', None)
        if trained is None:
            return None
        glyph = profiles.glyph_key(bank.extra, key) if source == 'supplement' else key
        return glyph in trained
    return False


def _coverage(bank, visible, origins):
    # Word hits cover all letters in that exact spelling. Composed words use
    # each underlying letter's provenance, even when the whole word fits on one tile.
    def groups(token):
        source = origins[token]
        if source.startswith('letter_'):
            return [(ch,bank.source(ch),1) for ch in token]
        return [(token,source,len(token))]
    parts = [item for token in visible for item in groups(token)]
    counts = Counter()
    for _,source,size in parts:
        counts[source] += size
    known = {key:_evidence(bank,key) for key in dict.fromkeys(k for k,_,_ in parts)}
    total = sum(counts.values())
    hits = sum(n for k,_,n in parts if known[k] is True)
    unknown = sum(n for k,_,n in parts if known[k] is None)
    return dict(characters=total, character_sources=dict(counts), sample_hits=hits,
                unknown_characters=unknown, sample_rate=round(hits/total,6) if total and not unknown else None)


def audit(bank, text):
    vocabulary = bank.direct
    if getattr(bank, 'word_layout', False):
        novel = {t for t in typeset.WORD.findall(text) if latin_layout.eligible(t)}
        vocabulary = bank.direct.keys() | bank.words.keys() | novel
    tokens = typeset.tokens(text, vocabulary)
    visible = [t for t in tokens if not t.isspace()]
    source = {t:bank.source(t) for t in dict.fromkeys(visible)}
    missing = ''.join(t for t in source if source[t] == 'missing')
    return tokens, {'missing': missing, 'tokens': len(visible), **_coverage(bank, visible, source),
                    'sources': dict(Counter(source[t] for t in visible))}


def check(bank, text, grid=None, *, personal=False, direct_only=False, automatic=False):
    tokens, info = audit(bank, text)
    blocked = info['missing']
    if personal or direct_only:
        # A model word does not replace component letters on a personal collection grid.
        keys = dict.fromkeys(t for t in typeset.tokens(text, bank.direct) if not t.isspace())
        known = {t:bank.source(t)=='direct' if direct_only else _evidence(bank,t) for t in keys}
        info['missing'] = ''.join(k for k,v in known.items() if v is False)
        info['unknown_training'] = ''.join(k for k,v in known.items() if v is None)
    # Only the Han subset of GB 2312 is supported by SDT. Other characters
    # (including later CJK extensions) can still be captured directly.
    candidates = ''.join(c for c in blocked
                         if '\u4e00' <= c <= '\u9fff' and c.encode('gb2312', 'ignore'))
    eligible = set(candidates)
    info.update(unrenderable=blocked, sdt_candidates=candidates,
                handwrite_required=''.join(c for c in blocked if c not in eligible))
    if info['missing']:
        info['next'] = '按顺序各写一次，拍照核对后建库或补入新版本，再用原文复查。'
    if grid is not None and info['missing']:
        from sheets import write_sheets
        try:
            info.update(write_sheets(info['missing'], grid, automatic=automatic))
        except FileExistsError:
            info['grid_error'] = '补写表目录已存在，请选新目录。已有内容未覆盖。'
        except OSError:
            info['grid_error'] = '无法写入补写表，请检查路径和权限，或直接照缺字清单补写。'
    return info


def _page(chunk, paper, ink, style, seed, transparent):
    compact = style == 'note' and paper == 'plain'
    scale = 2 if compact else 1
    page = typeset.draw_page(chunk, paper, ink, style, seed, scale, transparent)
    if compact:
        bbox = ImageOps.invert(page.convert('L')).point(lambda n: 255 if n > 12 else 0).getbbox()
        if bbox:
            fill = (255,255,255,0) if transparent else 'white'
            page = ImageOps.expand(page.crop(bbox), border=34*scale, fill=fill)
    if transparent:
        layer = Image.new('RGBA', page.size, typeset.COLORS[ink])
        layer.putalpha(page.getchannel('A'))
        page = layer
    return page, 300 * scale


def write(bank, text, out, *, style='auto', paper='plain', ink='black', seed=7, transparent=False):
    if transparent and paper != 'plain':
        raise ValueError('透明背景请选 plain。')
    tokens, report = audit(bank, text)
    if report['missing']:
        raise ValueError('缺字，请先补写 ' + report['missing'][:120])
    marks = bank.marks(tokens)
    assembled = typeset.assemble(tokens, marks, seed)
    items = latin_layout.spacing(tuple(assembled)) if getattr(bank, 'word_layout', False) else assembled
    rows = tuple(typeset.break_rows(items))
    if not rows or len(rows) > 50 * typeset.ROWS:
        raise ValueError('请提供非空正文，一次最多排版 50 页。')
    if style == 'auto':
        style = 'note' if len(rows) <= 15 else 'a4'
    out.mkdir(parents=True, exist_ok=False)
    paths = []
    for offset in range(0, len(rows), typeset.ROWS):
        chunk = rows[offset:offset+typeset.ROWS]
        if not any(chunk):
            continue
        number = len(paths) + 1
        page, dpi = _page(chunk, paper, ink, style, seed+number, transparent)
        path = out / f'page-{number:03}.png'
        with path.open('xb') as fp:
            page.save(fp, 'PNG', dpi=(dpi, dpi))
        with Image.open(path) as saved:
            saved.verify()
        paths.append(str(path))
    return {**report, 'files': paths, 'format': style}

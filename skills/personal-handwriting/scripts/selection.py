"""Select reviewed Hanzi by page. Keep all other labels outside the Hanzi budget."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

import numpy as np
from PIL import Image
import generate_sdt
import profiles
import typeset
from runtime import MAX_REFERENCES, usable_han

VALIDATION_LIMIT = 24
TEST_LIMIT = 40
EXTRAS = VALIDATION_LIMIT + TEST_LIMIT
Entries = tuple[tuple[str, Path], ...]


@dataclass(frozen=True)
class Selection:
    """Immutable storage; callers receive independent JSON-compatible views."""
    _files: tuple[Path, ...]
    _refs: Entries
    _validation: Entries
    _test: Entries
    _counts: tuple[tuple[str, int], ...]

    @property
    def inks(self):
        return list(self._files)

    @property
    def refs(self):
        return dict(self._refs)

    @property
    def validation(self):
        return dict(self._validation)

    @property
    def test(self):
        return dict(self._test)

    @property
    def counts(self):
        return dict(self._counts)


def sample_counts(keys, selected):
    han = sum(len(k)==1 and ('\u3400' <= k <= '\u9fff' or '\U00020000' <= k <= '\U000323af') for k in keys)
    digits = sum(len(k)==1 and k in '0123456789' for k in keys)
    letters = sum(len(k)==1 and k.isascii() and k.isalpha() for k in keys)
    words = sum(len(k)>1 for k in keys)
    return dict(han=han, digits=digits, letters=letters, words=words,
                symbols=len(keys)-han-digits-letters-words,
                selected_han=selected, reference_limit=MAX_REFERENCES)


def _candidates(folder, labels):
    directory = profiles.ordinary(folder / 'samples', True)
    for path in sorted(directory.glob('*.png')):
        match = re.fullmatch(r'[0-9]{3}-([0-9A-F]{4,6})\.png', path.name)
        if not match or int(match[1], 16) > 0x10ffff:
            raise ValueError('请使用 capture 返回的原始采集目录。')
        char = chr(int(match[1], 16))
        if char not in labels:
            raise ValueError('参考图与采集记录不匹配。')
        if usable_han(char):
            yield char, profiles.ordinary(path)


def _next(page, keys, exclude):
    for char, path in page:
        if char in keys:
            continue
        try:
            sample = generate_sdt.read_sample(path)
        except (ValueError, OSError, Image.DecompressionBombError):
            continue
        # Hash decoded, normalized ink rather than PNG metadata or a file name.
        digest = hashlib.sha256(np.asarray(sample, dtype=np.float32).tobytes()).digest()
        if digest not in exclude:
            return char, path, digest
    return None


def _balanced(pages):
    chosen, pixels = {}, set()
    while pages and len(chosen) < MAX_REFERENCES + EXTRAS:
        active = []
        for page in pages:
            # Preserve separate training labels even if two glyphs look identical.
            item = _next(page, chosen, pixels if len(chosen) >= MAX_REFERENCES else ())
            if item is None:
                continue
            char, path, digest = item
            chosen[char] = path
            pixels.add(digest)
            active.append(page)
            if len(chosen) == MAX_REFERENCES + EXTRAS:
                break
        pages = active
    return tuple(chosen.items())


def holdout_sizes(count):
    """Apportion only the surplus. A lone extra is kept for the final test."""
    total = min(EXTRAS, count)
    val = round(total * VALIDATION_LIMIT / EXTRAS)
    return val, total - val


def _ordered(entries):
    # Reproducible ordering independent of platform collation or Python hash seed.
    return tuple(sorted(entries, key=lambda k: hashlib.sha256(('train300|' + k[0]).encode()).digest()))


def check_training_images(chosen):
    """Catch contradictory labels before the expensive SDT generation step."""
    seen = {}
    for char, path in chosen.refs.items():
        gray = generate_sdt.read_gray(path)
        digest = hashlib.sha256(gray.tobytes()).digest()
        if digest in seen:
            raise ValueError(f'「{seen[digest]}」和「{char}」的字图完全相同，请先核对标注。')
        seen[digest] = char


def select(captures):
    inks = tuple(profiles.ordinary(profiles.ordinary(d, True) / 'ink.json') for d in captures)
    labels = [set(profiles.checked(typeset.load(ink))) for ink in inks]
    pages = [_candidates(ink.parent, keys) for ink,keys in zip(inks,labels,strict=True)]
    chosen = _balanced(pages)
    refs = _ordered(chosen[:MAX_REFERENCES])
    extras = _ordered(chosen[MAX_REFERENCES:])
    nval, ntest = holdout_sizes(len(extras))
    counts = dict(sample_counts(set().union(*labels),len(refs)),
                  validation_han=nval, test_han=ntest)
    return Selection(inks,refs,extras[:nval],extras[nval:],tuple(counts.items()))

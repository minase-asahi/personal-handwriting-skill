"""Shared supplemental ink and line breaking for English, numbers and symbols."""
import gzip
import json
from pathlib import Path
import re
import string
import zlib

MIXED_FILE = Path(__file__).resolve().parents[1] / 'assets' / 'base.json.gz'
MIXED_LIMIT = 2 * 1024 * 1024
_OPEN = frozenset("“‘（《「【([{〈")
_CLOSE = frozenset("、，。？！：；”’）》」】,.!?;:)]}%℃°…〉")
_OPERATORS = frozenset("=+-*/−±×÷≤≥≠≈⇒⇔→←<>")
_RUN = re.compile(r"[A-Za-z0-9Α-Ωα-ω]+(?:[.,:/@_’'‐‑\-][A-Za-z0-9]+)*(?:°[CF])?"
                  r"[%‰°℃℉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾₀-₎ₖₓₘₙ]*")


def mixed_glyphs(path=MIXED_FILE, expand=False):
    try:
        with gzip.open(path,'rb') as stream:
            data = stream.read(MIXED_LIMIT + 1)
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError('混排字库损坏，请重新获取完整文件。') from error
    if len(data) > MIXED_LIMIT:
        raise ValueError('混排字库超过大小限制。')
    doc = json.loads(data)
    if not isinstance(doc, dict) or doc.get('version') not in (1, 2):
        raise ValueError('混排字库格式错误。')
    glyphs = doc.get('glyphs')
    ascii_set = string.digits + string.ascii_letters + string.punctuation
    if (not isinstance(glyphs, dict) or not set(ascii_set) <= glyphs.keys()
            or not all(len(c) == 1 and not c.isspace() and not '\u3400' <= c <= '\u9fff'
                       and isinstance(v, list) and 1 <= len(v) <= 64 for c,v in glyphs.items())):
        raise ValueError('混排字库不完整。')
    wide = {chr(ord(c)+0xfee0):glyphs[c] for c in ascii_set}
    return wide | glyphs if expand else glyphs


def _narrow(c):
    return chr(ord(c)-0xfee0) if '！' <= c <= '～' else c


def space_width(tokens, index, normal):
    if index == 0 or index + 1 == len(tokens):
        return normal
    left, right = tokens[index-1], tokens[index+1]
    if left.isspace() or right.isspace():
        return normal
    return 10 if left in _OPERATORS or right in _OPERATORS else normal


def ink_selector(rng):
    """Keep the last variant per token inside a single rendering job."""
    last = {}
    def choose(token, count):
        nonlocal last
        if count == 1:
            return 0
        key = _narrow(token) if len(token) == 1 else token
        previous = last.get((key, count))
        sample = rng.randrange(count if previous is None else count - 1)
        index = sample + int(previous is not None and sample >= previous)
        last = {**last, (key, count): index}
        return index
    return choose


def _wrap_line(line, width):
    # Each item stands for one character or a complete handwritten English word.
    text = ''.join(_narrow(t[0]) for t, _, _ in line)
    internal = {i for m in _RUN.finditer(text) for i in range(m.start()+1,m.end())}
    start = 0
    while start < len(line):
        pos, used, safe = start, 0, start
        while pos < len(line) and used + line[pos][2] <= width:
            used += line[pos][2]
            pos += 1
            if (pos == len(line) or
                    (pos not in internal and text[pos-1] not in _OPEN and text[pos] not in _CLOSE)):
                safe = pos
        # Split inside a token sequence only if even an empty line cannot fit it.
        stop = safe if safe > start else max(start+1, pos)
        yield tuple(line[start:stop])
        start = stop


def wrap_mixed(items, width):
    line = []
    for item in items:
        if item[0] == '\n':
            if not line:
                yield ()
            yield from _wrap_line(line, width)
            line = []
        else:
            line.append(item)
    yield from _wrap_line(line, width)

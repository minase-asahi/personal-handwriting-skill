"""Render exclusively from a validated profile. No models or network on this path."""
from collections import Counter
from pathlib import Path
import unicodedata

from PIL import Image, ImageOps

import ingest
import typeset


def read_text(path):
    text = ingest.read_document(path).replace('\t','    ').replace('\u00a0',' ').replace('\u202f',' ')
    if len(text) > 12000 or any(
        c != '\n' and (unicodedata.category(c).startswith('C') or
                      (c.isspace() and c not in ' 　')) for c in text
    ):
        raise ValueError('正文含不支持的控制符或超过 12000 字，请检查或分段。')
    return text


def audit(bank, text):
    tokens = typeset.tokens(text, bank.direct)
    visible = [t for t in tokens if not t.isspace()]
    source = {t:bank.source(t) for t in dict.fromkeys(visible)}
    missing = ''.join(t for t in source if source[t] == 'missing')
    return tokens, {'missing': missing, 'tokens': len(visible),
                    'sources': dict(Counter(source[t] for t in visible))}


def check(bank, text, grid=None, *, personal=False):
    tokens, info = audit(bank, text)
    if personal:
        gaps = ''.join(t for t in dict.fromkeys(tokens)
                       if not t.isspace() and bank.source(t) != 'direct')
        info = {**info, 'unrenderable': info['missing'], 'missing': gaps}
    if grid is not None and info['missing']:
        from photo_ops import generate_missing_grid_sheets
        if len(info['missing']) > 504:
            raise ValueError('一次最多打印 504 个补写格，请缩短样文。')
        grid.mkdir(parents=True, exist_ok=False)
        pages = generate_missing_grid_sheets(list(info['missing']), str(grid))
        return {**info, 'sheets':pages}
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
    rows = tuple(typeset.break_rows(typeset.assemble(tokens, marks, seed)))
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

"""Proportional layout for reviewed grayscale ink masks. Measurements use 300 dpi."""
from dataclasses import dataclass
from pathlib import Path
import base64
import io
import json
import random
import re

from PIL import Image, ImageDraw, ImageFilter
from mixed import ink_selector, space_width, wrap_mixed

WIDTH, HEIGHT = 2480, 3508
LEFT, TOP, LEADING = 216, 270, 124
LINE_WIDTH, ROWS = WIDTH - LEFT * 2, 24
COLORS = {"black": "#242526", "blue": "#173986"}
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*|.", re.S)


@dataclass(frozen=True)
class Mark:
    mask: Image.Image
    width: int
    height: int
    rise: int
    advance: int


def tokens(text, library):
    return [token for chunk in WORD.findall(text)
            for token in ([chunk] if chunk in library else chunk)]


def load(path: Path):
    if not path.is_file():
        raise ValueError("缺少个人字库，请先导入核对过的字形。")
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("字库文件过大。")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("字库格式错误。")
    records = data.get("glyphs")
    if not isinstance(records, dict) or not records:
        raise ValueError("字库为空。")
    return records


def decode(record):
    if not isinstance(record, dict):
        raise ValueError("字形记录无效。")
    dims, png = record.get("metrics"), record.get("png")
    if (not isinstance(dims, list) or len(dims) != 4 or not isinstance(png, str)
            or len(png) > 160000 or not all(type(d) is int for d in dims)):
        raise ValueError("字形参数无效。")
    w, h, rise, step = dims
    if not (1 <= w <= 800 and 1 <= h <= 98 and 0 <= rise <= 87
            and h-rise <= 56 and w <= step <= 810):
        raise ValueError("字形尺寸超出范围。")
    with Image.open(io.BytesIO(base64.b64decode(png, validate=True)), formats=["PNG"]) as raw:
        if raw.mode != "L" or raw.width > 500 or raw.height > 200 or not raw.getbbox():
            raise ValueError("无效的笔画图像。")
        return Mark(raw.copy(), *dims)


def prepare_marks(sequence, library):
    wanted = tuple(dict.fromkeys(t for t in sequence if not t.isspace()))
    missing = "".join(t for t in wanted if t not in library)
    if missing:
        raise ValueError("缺字（按首次出现排序） " + missing)
    def options(t):
        entries = library[t]
        if not isinstance(entries, list) or not 1 <= len(entries) <= 64:
            raise ValueError("无效的样本数量。")
        return tuple(decode(entry) for entry in entries)
    return {t: options(t) for t in wanted}


def assemble(sequence, marks, seed):
    rng = random.Random(seed)
    choose = ink_selector(rng)
    tokens_in = tuple(sequence)
    for index, token in enumerate(tokens_in):
        if token.isspace():
            step = space_width(tokens_in,index,36) if token == ' ' else {"　":77,"\n":0}[token]
            yield token, None, step
        else:
            variants = marks[token]
            mark = variants[choose(token,len(variants))] if len(variants) > 1 else rng.choice(variants)
            yield token, mark, mark.advance + rng.randint(0, 3)


def break_rows(items):
    yield from wrap_mixed(items, LINE_WIDTH)


def _ink_curve(level):
    # A soft shoulder keeps subpixel coverage on faint pen strokes.
    t = min(1., max(0., (level - 43) / 128))
    return max(round(.64 * (level - 10)), round(255 * t * t * (3 - 2 * t)))


_INK_CURVE = tuple(map(_ink_curve, range(256)))


def resize_ink(mask, size):
    """Reconstruct soft photographed ink at print size without changing the stored mask."""
    zoom = max(size[0] / mask.width, size[1] / mask.height)
    histogram = mask.histogram()
    visible = sum(histogram[22:])
    # Some captures have already been upsampled. Detect their broad grey edges
    # independently of the recorded pixel dimensions.
    soft = sum(histogram[32:224]) > visible * .58
    if not visible or (zoom < 1.25 and not soft):
        return mask.resize(size, Image.Resampling.LANCZOS)
    enlarged = mask.resize(size, Image.Resampling.BICUBIC)
    radius = min(7., max(1.1, zoom * 1.15))
    smooth = enlarged.filter(ImageFilter.GaussianBlur(min(1.3, .34 * zoom)))
    contrasted = smooth.filter(ImageFilter.UnsharpMask(radius, 130, 3))
    sharpened = contrasted.point(_INK_CURVE)
    if not sharpened.getbbox():
        return enlarged
    return sharpened.filter(ImageFilter.GaussianBlur(.48))


def draw_row(page, row, base, color, rng, scale=1, alpha=None):
    x = LEFT*scale
    for _, mark, step in row:
        if mark is not None:
            ratio = rng.uniform(.967, 1.017)
            size = (min(step*scale, round(mark.width*ratio*scale)), round(mark.height*ratio*scale))
            mask = resize_ink(mark.mask, size)
            top = base*scale - round(mark.rise*ratio*scale) + rng.randint(-3,3)*scale
            left = x + (step*scale-size[0])//2
            page.paste(color, (left, top, left+size[0], top+size[1]), mask)
            if alpha is not None:
                alpha.paste(255, (left, top, left+size[0], top+size[1]), mask)
        x += step*scale


def draw_page(rows, paper, ink, style, seed, scale=1, transparent=False):
    height = HEIGHT if style == "a4" else 148 + LEADING*len(rows)
    start = TOP if style == "a4" else 70
    page = Image.new("RGB", (WIDTH*scale, height*scale), "white")
    alpha = Image.new("L", page.size) if transparent else None
    pen = ImageDraw.Draw(page)
    if paper == "ruled":
        for index in range(ROWS if style == "a4" else len(rows)):
            y = start + index * LEADING + 100
            pen.line(((LEFT-50)*scale,y*scale,(WIDTH-LEFT+50)*scale,y*scale), fill="#b7cbd8",width=2*scale)
    rng = random.Random(seed)
    for i, row in enumerate(rows):
        draw_row(page, row, start + LEADING*i + 82, COLORS[ink], rng, scale, alpha)
    if alpha is not None:
        page.putalpha(alpha)
    return page

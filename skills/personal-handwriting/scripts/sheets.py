"""A4 practice sheets and their local capture plans. Keep handwriting outside the repo."""
# Font lookup adapted from Elizhng/personal-handwriting, see references/Elizhng-MIT.txt.
from functools import lru_cache
import hashlib
import json
import os

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1654, 2339   # A4, 200 dpi
CORNERS = ((84, 84), (WIDTH-84, 84), (WIDTH-84, HEIGHT-84), (84, HEIGHT-84))
PER_PAGE = 168
BATCH = 3 * PER_PAGE
INK, ACCENT, MUTED = '#162d40', '#12685f', '#506679'


@lru_cache(maxsize=24)
def load_ui_font(size: int = 24):
    """Cross-platform CJK-capable font loader for labels, grids, and contact sheets."""
    candidates = [
        # macOS
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        # Linux
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        # Windows
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for fp in candidates:
        if os.path.exists(fp):
            try:
                index = 2 if fp.endswith("NotoSansCJK-Regular.ttc") else 0
                return ImageFont.truetype(fp, size, index=index)
            except Exception:
                continue
    return ImageFont.load_default()


def cells(count):
    """Return just the writing areas, excluding examples, numbers and borders."""
    if count <= 4:
        pitch = min(632, 1728 // count)
        side = min(480, pitch-52)
        for i in range(count):
            y = 1200 - pitch * count // 2 + pitch*i + (pitch-side)//2
            yield (1144-side//2, y, 1144+side//2, y+side)
        return
    cols, rows = ((4, 4) if count <= 16 else (6, 6) if count <= 36 else
                  (8, 9) if count <= 72 else (12, 14))
    dx, dy = 1416 // cols, 1806 // rows
    size = min(dx-16, round(dy*.69))
    for i in range(count):
        row, col = divmod(i, cols)
        x = 119 + col*dx + (dx-size)//2
        y = 305 + (row+1)*dy - size - 5
        yield x, y, x+size, y+size


def code_points(chars):
    """A page ID ties a returned photo to the right characters and order."""
    bits = hashlib.sha256(chars.encode('utf-8')).digest()[:3]
    for index in range(24):
        yield 1076 + index*19, 2194, (bits[index//8] >> (index%8)) & 1


def _mask_id(font, ch):
    mask = font.getmask(ch)
    return mask.size, bytes(mask)


def _page(chars, page, total, fallback):
    img = Image.new('RGB', (WIDTH, HEIGHT), 'white')
    draw = ImageDraw.Draw(img)
    small = len(chars) <= 4
    def label(x, y, val, size, color=INK, anchor='lm'):
        draw.text((x, y), val, font=load_ui_font(size), fill=color, anchor=anchor)
    for x, y in CORNERS:
        draw.rectangle((x-23,y-23,x+23,y+23), fill='#111111')
    ui = load_ui_font(28)
    chinese = _mask_id(ui, '写') != _mask_id(ui, chr(0x10ffff))
    draw.rectangle((128, 125, 139, 187), fill=ACCENT)
    label(166, 150, '手写补字单' if chinese else 'Handwriting samples', 58)
    label(1524, 154, f'{len(chars)} 字     /     第 {page} 页，共 {total} 页' if chinese
          else f'{len(chars)} samples     /     {page} of {total}', 29, ACCENT, 'rm')
    hint = '用黑色笔在右侧空框里各写一次，笔画与边框之间请留白。' if small else '用黑色笔在每个字下方的空框里写一次，笔画与边框之间请留白。'
    label(128, 237, hint if chinese else 'Write once in each empty box. Use black ink and leave space at the edges.', 29, MUTED)
    draw.line((128, 296, 1526, 296), fill='#9bbeb7', width=3)
    for i, (ch, rect) in enumerate(zip(chars, cells(len(chars)), strict=True)):
        l,t,r,b = rect
        x,y = (l+r)//2, (t+b)//2
        font_size = 198 if small else min(72, round((b-t)*.29))
        font = load_ui_font(font_size)
        code = f'U+{ord(ch):04X}'
        missing = _mask_id(font, ch) == _mask_id(font, chr(0x10ffff))
        if missing:
            fallback.append(ch)
        if small:
            label(154, y, f'{i+1:02}', 39, ACCENT)
            label(492, y-52, code if missing else ch, 59 if missing else font_size, INK, 'mm')
            if not missing:
                label(492, y+114, code, 26, MUTED, 'mm')
            draw.line([(735,y),(801,y)], fill=ACCENT, width=4)
            draw.line([(784,y-16),(801,y),(784,y+16)], fill=ACCENT, width=4)
        else:
            label(x, t-round((b-t)*.24), code if missing else ch,
                  min(18,font_size) if missing else font_size, INK, 'mm')
        draw.rectangle(rect, outline='#88a8aa', width=3 if small else 2)
    draw.line((128, 2145, 1526, 2145), fill='#c1cfda', width=2)
    label(128, 2194, '写完请正对纸面拍照，保留四角黑块和整页内容。' if chinese
          else 'Photograph the full sheet, including all four corner squares.', 25, MUTED)
    for x,y,bit in code_points(chars):
        draw.rectangle((x-6,y-6,x+6,y+6), fill=INK if bit else '#e1ebed')
    return img


def write_sheets(missing, folder, *, automatic=False):
    """Never reuse an output directory or write page data into it twice."""
    for i in range(1, 101):
        dest = folder if i == 1 else folder.with_name(f'{folder.name}-{i}')
        try:
            dest.mkdir(mode=0o700, parents=True, exist_ok=False)
            break
        except FileExistsError:
            if not automatic or i == 100:
                raise
    pages, paths, specs, fallback = [], [], [], []
    chunks = [missing[i:i+PER_PAGE] for i in range(0,min(len(missing),BATCH),PER_PAGE)]
    for index, chars in enumerate(chunks, 1):
        img = _page(chars, index, len(chunks), fallback)
        png = dest / f'missing_grid_p{index}.png'
        spec = png.with_suffix('.json')
        img.save(png, dpi=(200,200))
        spec.write_text(json.dumps({'sheet':chars}, ensure_ascii=False), encoding='utf-8')
        pages.append(img)
        paths.append(str(png))
        specs.append(str(spec))
    pdf = dest/'missing_grid.pdf'
    pages[0].save(pdf, save_all=True, append_images=pages[1:], resolution=200, quality=93)
    result = {'sheets':paths+[str(pdf)], 'specs':specs, 'remaining':max(0,len(missing)-BATCH)}
    if fallback:
        result['fallback_labels'] = ''.join(fallback)
        result['grid_warning'] = '当前字体缺少部分标签，已标出 Unicode 编号，请同时提供原字清单。'
    return result

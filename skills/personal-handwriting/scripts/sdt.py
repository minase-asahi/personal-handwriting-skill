"""Render locally precomputed SDT paths without PyTorch or a GPU."""
from dataclasses import dataclass
from functools import lru_cache
import gzip
import json
import zlib
from PIL import Image, ImageDraw, ImageOps
LIMIT = 12 * 1024 * 1024
PEN = 25


def decode(lines):
    """Read one glyph as immutable, bounded pen-down segments on a 512-unit grid."""
    if not isinstance(lines, list) or not lines or not all(isinstance(line, list) for line in lines):
        raise ValueError("笔画组无效。")
    if sum(map(len, lines)) > 480:
        raise ValueError("单字笔画过长。")
    for line in lines:
        if (not line or len(line) % 2 or
                any(type(x) is not int or not 32 <= x <= 480 for x in line)):
            raise ValueError("笔画坐标无效。")
    paths = tuple(tuple(zip(line[::2], line[1::2])) for line in lines)
    points = tuple(p for stroke in paths for p in stroke)
    if not any(max(axis) - min(axis) == 448 for axis in zip(*points)):
        raise ValueError("笔画范围无效。")
    return paths


def load(path, partial=False):
    try:
        with gzip.open(path, 'rb') as f:
            data = f.read(LIMIT + 1)
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ValueError("SDT 字库损坏，请重新获取完整文件。") from exc
    if len(data) > LIMIT:
        raise ValueError("SDT 字库超过大小限制。")
    obj = json.loads(data)
    if not isinstance(obj, dict) or obj.get('format') != 'sdt-pen-v1' or obj.get('width') != PEN:
        raise ValueError("SDT 字库格式不匹配。")
    glyphs = obj.get('glyphs')
    if (not isinstance(glyphs, dict) or not 1 <= len(glyphs) <= 6763 or
            (not partial and len(glyphs) != 6763) or
            not all(len(c) == 1 and '\u4e00' <= c <= '\u9fff'
                    and c.encode('gb2312', errors='ignore') for c in glyphs)):
        raise ValueError("SDT 字库不完整。")
    return {c: decode(lines) for c, lines in glyphs.items()}


@lru_cache(maxsize=256)
def raster(paths):
    """Match the local SDT preview, then convert white paper to a typesetting mask."""
    surface = Image.new('L', (512, 512), 255)
    draw = ImageDraw.Draw(surface)
    r = PEN // 2
    for line in paths:
        draw.line(line, fill=0, width=PEN, joint='curve')
        for x, y in (line[0], line[-1]):
            draw.ellipse((x-r, y-r, x+r, y+r), fill=0)
    return ImageOps.invert(surface.resize((256, 256), Image.Resampling.LANCZOS))


@dataclass(frozen=True)
class ModelMark:
    strokes: tuple
    width: int = 78
    height: int = 89
    rise: int = 77
    advance: int = 87

    @property
    def mask(self):
        return raster(self.strokes)

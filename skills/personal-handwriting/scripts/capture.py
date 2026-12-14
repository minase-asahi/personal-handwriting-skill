"""Extract human-reviewable glyph candidates from a local photograph."""
import base64
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from photo_ops import (cluster_row_components, is_cjk, label_connected_components_8,
                       load_ui_font, normalize_illumination_to_rgba)
from typeset import decode

MAX_PIXELS = 40_000_000
MAX_COUNT = 256
REVIEW_CELL = (142, 148)
UNCLEAR = "行数或字数和照片不符，或字迹过近。请检查原文、缩小裁切范围或改用逐字框。"


def _bounded(path, limit):
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("输入文件为空、不存在或过大。")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("文件过大。")
    return raw


def _open_photo(path):
    try:
        with Image.open(BytesIO(_bounded(path, 32 << 20)), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > MAX_PIXELS or getattr(img, "is_animated", False):
                raise ValueError("请使用不超过 4000 万像素的单张照片。")
            fixed = ImageOps.exif_transpose(img)
            if "A" in fixed.getbands() or "transparency" in fixed.info:
                rgba = fixed.convert("RGBA")
                white = Image.new("L", fixed.size, 255)
                white.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
                return white
            return fixed.convert("L")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("照片读取失败，请使用 JPEG、PNG 或 WebP。") from exc


def _rect(coords, size, normalized=False):
    if not isinstance(coords, list) or len(coords) != 4:
        raise ValueError("需要四个边界坐标。")
    limit_x, limit_y = (1, 1) if normalized else size
    valid = (int, float) if normalized else (int,)
    left, top, right, bottom = coords
    if not (all(type(v) in valid for v in coords) and
            0 <= left < right <= limit_x and 0 <= top < bottom <= limit_y):
        raise ValueError("裁切范围或坐标格式有误。")
    scale = size if normalized else (1, 1)
    rect = tuple(round(n * k) for n, k in zip(coords, scale * 2))
    if min(rect[2] - rect[0], rect[3] - rect[1]) < 4:
        raise ValueError("裁切范围过小。")
    return rect


def _labels(plan):
    if not isinstance(plan, dict) or set(plan) not in ({"rows"}, {"rows", "crop"}, {"boxes"}):
        raise ValueError("请给出逐行原文 rows 和可选的 crop，或逐字位置 boxes。")
    fields = plan.get("rows", plan.get("boxes"))
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_COUNT:
        raise ValueError("请提供 1 到 256 个字。")
    if "boxes" in plan:
        if not all(isinstance(b, dict) and set(b) == {"char", "box"}
                   and isinstance(b["char"], str) and len(b["char"]) == 1 for b in fields):
            raise ValueError("每个字框需要单个字符 char 和坐标 box。")
        return "".join(b["char"] for b in fields)
    if not all(isinstance(row, str) and row for row in fields):
        raise ValueError("每行需要非空字符串。")
    return "".join(fields)


def _read_plan(spec):
    plan = json.loads(_bounded(spec, 128 << 10).decode("utf-8-sig"))
    chars = _labels(plan)
    if len(chars) > MAX_COUNT or max(Counter(chars).values()) > 64:
        raise ValueError("每批最多 256 字，同一字符最多 64 个样本。")
    if any(not c.isprintable() or c.isspace() or unicodedata.category(c).startswith("M")
           for c in chars):
        raise ValueError("标签只能包含可见的单字，逐行原文请省去空格。")
    return plan


def _mask(img):
    rgba, _ = normalize_illumination_to_rgba(img, max_dim=2800)
    alpha = rgba[:, :, 3]
    if np.mean(alpha >= 80) > 0.90:
        raise ValueError("照片过暗，请在光线均匀的地方重拍。")
    return alpha


def _clean(alpha):
    ink = Image.fromarray(np.where(alpha >= 22, alpha, 0).astype("uint8"))
    bounds = ink.getbbox()
    if not bounds or (alpha >= 42).sum() < 8:
        raise ValueError("字框空白、模糊或过暗，请核对采样区域。")
    return ink.crop(bounds)


def _box_mask(image):
    """A small cell can contain more ink than paper at the page estimator's scale."""
    if max(image.size) > 2300:
        image = ImageOps.contain(image, (2300, 2300), Image.Resampling.LANCZOS)
    gray = np.asarray(image, dtype=np.float32)
    dark, paper, highlight = map(float, np.percentile(gray, [1.25, 79, 92]))
    contrast = paper-dark
    if contrast < 14 or contrast < 5*(highlight-paper):
        raise ValueError("字框与纸面反差不足，请检查位置或换一张清晰的照片。")
    floor = max(5.0, contrast*0.15, (highlight-paper)*2.4)
    level = np.clip((paper-gray-floor)/(contrast-floor), 0, 1)
    alpha = np.rint(level**0.85*255).astype("uint8")
    # Remove isolated specks before obtaining bounds, keeping one-pixel-wide lines.
    h, w = alpha.shape
    binary = np.pad((alpha >= 22).astype("uint8"), 1)
    neighbors = sum(binary[y:y+h, x:x+w] for y in range(3) for x in range(3))
    return _clean(np.where(neighbors >= 3, alpha, 0))


def _boxed(image, boxes):
    rectangles = [_rect(item["box"], image.size) for item in boxes]
    if len(set(rectangles)) != len(rectangles):
        raise ValueError("同一字框不能重复标注。")
    if sum((r-l)*(b-t) for l, t, r, b in rectangles) > 2 * MAX_PIXELS:
        raise ValueError("字框重叠面积过大，请分批标注。")
    return [(item["char"], _box_mask(image.crop(rect)))
            for item, rect in zip(boxes, rectangles)]


def _intervals(components, axis):
    bands = []
    for entry in sorted(components, key=lambda c: c["bbox"][axis]):
        left, right = entry["bbox"][axis::2]
        if bands and left <= bands[-1][1]:
            bands[-1] = (bands[-1][0], max(bands[-1][1], right))
        else:
            bands.append((left, right))
    return bands


def _row_groups(components, count):
    bands = _intervals(components, 1)
    if len(bands) < count:
        raise ValueError(UNCLEAR)
    gaps = sorted(((b[0]-a[1], a[1]) for a, b in zip(bands, bands[1:])), reverse=True)
    rows = sorted(mid for _, mid in gaps[:count-1])
    splits = [0, *rows, bands[-1][1]]
    return [[c for c in components if a <= c["bbox"][1] < b]
            for a, b in zip(splits, splits[1:])]


def _slice_row(row, chars, labels, alpha):
    row_height = max(c["bbox"][3] for c in row) - min(c["bbox"][1] for c in row)
    if len(_intervals(row, 0)) < len(chars) or len(row) > 900:
        raise ValueError(UNCLEAR)
    groups = cluster_row_components(row, len(chars), row_height)
    if len(groups) != len(chars):
        raise ValueError(UNCLEAR)
    for c, group in zip(chars, groups):
        left, right = group["x0"], group["x1"]
        if right-left > row_height*1.6 and c not in "一-−—_" and (is_cjk(c) or len(chars) > 1):
            raise ValueError(UNCLEAR)
        if is_cjk(c) and c not in "丨亅丿" and right-left < row_height*0.13:
            raise ValueError(UNCLEAR)
        area = np.s_[group["y0"]:group["y1"], left:right]
        pixels = np.where(np.isin(labels[area], group["cids"]), alpha[area], 0)
        yield c, _clean(pixels)


def _rows(image, plan):
    crop = _rect(plan.get("crop", [0, 0, 1, 1]), image.size, normalized=True)
    alpha = _mask(image.crop(crop))
    binary = alpha >= 30
    if np.count_nonzero(binary[:, 1:] != binary[:, :-1]) > 300_000:
        raise ValueError("照片杂点过多，请裁切或改用逐字框。")
    labels, components = label_connected_components_8(binary)
    visible = [c for c in components if c["area"] >= 6]
    if not visible or len(visible) > 5000:
        raise ValueError(UNCLEAR)
    groups = _row_groups(visible, len(plan["rows"]))
    return [pair for group, chars in zip(groups, plan["rows"])
            for pair in _slice_row(group, chars, labels, alpha)]


def _metrics(char, mask):
    if is_cjk(char):
        factor = min(77 / mask.width, 84 / mask.height)
        width, height = max(1, round(mask.width*factor)), max(1, round(mask.height*factor))
        return [width, height, 34+height//2, 87]
    height = 46 if char in "acemnorsuvwxz" else 64
    baseline = height - 14 if char in "gjpqy" else height
    if char in ".,，。·":
        height, baseline = 13, 9
    elif char in "+=−-×÷":
        height, baseline = (6, 30) if char in "−-" else (28, 41)
    width = max(6, min(68, round(height*mask.width/mask.height)))
    return [width, height, baseline, width+8]


def _fit(mask, side, padded=False):
    ratio = side / max(mask.size)
    size = tuple(max(1, round(n*ratio)) for n in mask.size)
    resized = mask.resize(size, Image.Resampling.LANCZOS)
    if not padded:
        return resized
    canvas = Image.new("L", (side, side), 255)
    canvas.paste(ImageOps.invert(resized), ((side-size[0])//2, (side-size[1])//2))
    return canvas


def _record(char, mask):
    stream = BytesIO()
    _fit(mask, 180).save(stream, "PNG")
    record = {"png": base64.b64encode(stream.getvalue()).decode("ascii"),
              "metrics": _metrics(char, mask)}
    decode(record)
    return record


def _review(pairs, out):
    w, h = REVIEW_CELL
    cols = min(8, len(pairs))
    canvas = Image.new("RGB", (cols*w, ((len(pairs)+cols-1)//cols)*h), "white")
    draw, font = ImageDraw.Draw(canvas), load_ui_font(16)
    for i, (char, mask) in enumerate(pairs):
        x, y = i % cols*w, i // cols*h
        draw.text((x+5, y+4), f"{i+1}  {char}  U+{ord(char):04X}", fill="#384757", font=font)
        canvas.paste(_fit(mask, 106, padded=True), (x+16, y+32))
    canvas.save(out / "review.png")


def capture(photo: Path, spec: Path, out: Path) -> dict:
    """Prepare a new candidate folder. Review the sheet before importing ink.json."""
    if out.exists() or out.is_symlink():
        raise FileExistsError("采样目录已存在，请使用新目录。")
    plan = _read_plan(spec)
    image = _open_photo(photo)
    pairs = _boxed(image, plan["boxes"]) if "boxes" in plan else _rows(image, plan)
    glyphs = {}
    for char, mask in pairs:
        glyphs.setdefault(char, []).append(_record(char, mask))
    out.mkdir(parents=True, exist_ok=False)
    (out / "samples").mkdir()
    samples = [(c, m) for c, m in pairs if is_cjk(c)]
    for i, (c, mask) in enumerate(samples):
        sample = _fit(mask, 54, padded=True)
        ImageOps.expand(sample, border=5, fill=255).save(out / "samples" / f"{i+1:03}-{ord(c):04X}.png")
    _review(pairs, out)
    ink = out / "ink.json"
    with ink.open("x", encoding="utf8") as stream:
        json.dump({"version": 1, "glyphs": glyphs}, stream, ensure_ascii=False, separators=(",", ":"))
    return {"captured": len(pairs), "distinct": len(glyphs), "samples": len(samples),
            "review": str(out / "review.png"), "ink": str(ink)}

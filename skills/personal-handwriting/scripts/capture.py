"""Extract human-reviewable glyph candidates from a local photograph."""
import base64
from io import BytesIO
import json
from pathlib import Path
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from photo_ops import (cluster_row_components, is_cjk, label_connected_components_8,
                       normalize_illumination_to_rgba)
from profiles import valid_key
import sheets
from typeset import decode

MAX_PIXELS = 40_000_000
MAX_COUNT = 256
MAX_VARIANTS = 64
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
    if isinstance(plan, dict) and set(plan) == {'sheet'}:
        chars = plan['sheet']
        if not isinstance(chars, str) or not 1 <= len(chars) <= sheets.PER_PAGE:
            raise ValueError('补写表标注有误，请用同一页的 JSON 文件。')
        return chars
    if not isinstance(plan, dict) or set(plan) not in ({"rows"}, {"rows", "crop"}, {"boxes"}):
        raise ValueError("请给出逐行原文 rows 和可选的 crop，或逐字位置 boxes。")
    fields = plan.get("rows", plan.get("boxes"))
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_COUNT:
        raise ValueError("请提供 1 到 256 个字。")
    if "boxes" in plan:
        if not all(isinstance(b, dict) and set(b) == {"char", "box"}
                   and valid_key(b["char"]) for b in fields):
            raise ValueError("每个框需要坐标 box，char 可填单个字符或最多 32 个字符的英文单词。")
        # A box is one training sample even when the label contains several letters.
        return tuple(b["char"] for b in fields)
    if not all(isinstance(row, str) and row for row in fields):
        raise ValueError("每行需要非空字符串。")
    return "".join(fields)


def _read_plan(spec):
    plan = json.loads(_bounded(spec, 128 << 10).decode("utf-8-sig"))
    chars = _labels(plan)
    if len(chars) > MAX_COUNT:
        raise ValueError("每批最多 256 字。")
    if any(not c.isprintable() or c.isspace() or unicodedata.category(c[0]).startswith("M")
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


def _remove_dotted_rules(alpha):
    """Remove rows of faint dots while protecting the darker strokes they cross."""
    h, w = alpha.shape
    # Bound the cost of component labeling for large or very noisy boxes.
    mask = (alpha >= 22) & (alpha < 150)
    if w < 24 or max(h, w) > 512 or np.count_nonzero(mask[:, 1:] != mask[:, :-1]) > 12000:
        return alpha
    labels, components = label_connected_components_8(mask)
    size = max(4, round(max(h, w) * .08))
    dots = [c for c in components if c['h'] <= size and c['w'] <= 2 * size
            and c['area'] <= size * size]
    # Four dots can be a handwritten radical. Require a longer row of marks.
    min_dots = 5
    if len(dots) < min_dots:
        return alpha

    # Allow for camera tilt, but require marks spread across the box.
    rows = np.array([(c['bbox'][1] + c['bbox'][3]) // 2 for c in dots])
    cols = np.array([(c['bbox'][0] + c['bbox'][2]) // 2 for c in dots])

    def aligned(row):
        nearby = np.flatnonzero(abs(rows - row) <= size)
        return len(nearby) >= min_dots and np.ptp(cols[nearby]) >= w * .30

    rules = {row for row in np.unique(rows) if aligned(row)}
    discard = [dot['id'] for dot, y in zip(dots, rows) if y in rules]
    return np.where(np.isin(labels, discard), 0, alpha)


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
    return _clean(_remove_dotted_rules(np.where(neighbors >= 3, alpha, 0)))


def _boxed(image, boxes):
    rectangles = [_rect(item["box"], image.size) for item in boxes]
    if len(set(rectangles)) != len(rectangles):
        raise ValueError("同一字框不能重复标注。")
    if sum((r-l)*(b-t) for l, t, r, b in rectangles) > 2 * MAX_PIXELS:
        raise ValueError("字框重叠面积过大，请分批标注。")
    return [(item["char"], _box_mask(image.crop(rect)))
            for item, rect in zip(boxes, rectangles)]


def _sheet_corners(image):
    # Search only near the corners on a bounded thumbnail. Reject ambiguous or
    # badly cropped pages rather than interpreting the printed samples as ink.
    thumb = ImageOps.contain(image, (1250, 1250)) if max(image.size) > 1250 else image
    gray = np.asarray(thumb)
    h, w = gray.shape
    if w < 500 or not 1.05 < h/w < 1.9:
        raise ValueError('请正向拍摄整张竖版补写表，保留四角黑块。')
    corners = []
    for x,y in ((0,0),(1,0),(1,1),(0,1)):
        x0,y0 = x*(w-w//4),y*(h-h//5)
        region = gray[y0:y0+h//5, x0:x0+w//4]
        mask = region < np.percentile(region, 80) * .59
        if np.sum(mask[:,1:] != mask[:,:-1]) > 9000:
            raise ValueError('补写表角落杂点过多，请铺平并重新拍摄。')
        _, components = label_connected_components_8(mask)
        options = [k for k in components if .012*w < k['w'] < .055*w
                   and .66 < k['h']/k['w'] < 1.5 and k['area'] > .67*k['w']*k['h']]
        if not options:
            raise ValueError('未检测到完整的四角黑块，请重拍或改用逐字框。')
        a,b,c,d = max(options, key=lambda k:k['area'])['bbox']
        corners.append(((x0+(a+c)/2)*image.width/w, (y0+(b+d)/2)*image.height/h))
    return corners


def _sheet(image, chars):
    # Solve the output-to-input mapping expected by Pillow's perspective transform.
    matrix, points = [], []
    for (x,y),(u,v) in zip(sheets.CORNERS, _sheet_corners(image)):
        matrix.extend([[x,y,1,0,0,0,-u*x,-u*y], [0,0,0,x,y,1,-v*x,-v*y]])
        points.extend([u,v])
    try:
        coeffs = np.linalg.solve(matrix, points)
    except np.linalg.LinAlgError as exc:
        raise ValueError('无法校正补写表，请正对纸面重新拍摄。') from exc
    page = image.transform((sheets.WIDTH,sheets.HEIGHT), Image.Transform.PERSPECTIVE,
                           tuple(coeffs), Image.Resampling.BICUBIC, fillcolor=255)
    gray = np.asarray(page)
    for x,y,expected in sheets.code_points(chars):
        threshold = np.median(gray[y-30:y-14,x-7:x+8]) * .65
        if (np.median(gray[y-3:y+4,x-3:x+4]) < threshold) != bool(expected):
            raise ValueError('补写表页码、方向或定位不符，请核对原页与 JSON，或改用逐字框。')
    pairs = []
    for i, (char, (l,t,r,b)) in enumerate(zip(chars, sheets.cells(len(chars))), 1):
        try:
            area = page.crop((l+7,t+7,r-6,b-6))
            mask = _mask(area)
            if np.count_nonzero(mask >= 90) < max(8, mask.size * .00065):
                raise ValueError
            pairs.append((char, _clean(mask)))
        except ValueError as exc:
            raise ValueError(f'第 {i} 格「{char}」空白或不清晰，请补写或单独框选已写的字。') from exc
    return pairs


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
    by_id = {comp['id']:comp for comp in row}
    has_cjk = any(map(is_cjk, chars))
    for position, (c, group) in enumerate(zip(chars, groups), 1):
        left, right = group["x0"], group["x1"]
        height = group["y1"] - group["y0"]
        # Never silently squeeze a whole letter into a punctuation cell, or
        # absorb a separated punctuation mark when a transcript is too short.
        pieces = _intervals([by_id[i] for i in group['cids']], 0)
        gap = max((b[0]-a[1] for a,b in zip(pieces, pieces[1:])), default=0)
        if ((c in '，。、,.·' and max(right-left, height) > .60*row_height and has_cjk)
                or (is_cjk(c) and gap > .18*row_height and right-left > .92*row_height)
                or (is_cjk(c) and max(right-left, height) < .30*row_height)):
            raise ValueError(f'第 {position} 个字符「{c}」附近疑似漏字或错切，请核对标点和逐行原文，或改用逐字框。')
        if right-left > row_height*1.6 and c not in "一-−—_" and (is_cjk(c) or len(chars) > 1):
            raise ValueError(UNCLEAR)
        if is_cjk(c) and c not in "丨亅丿" and right-left < row_height*0.13:
            raise ValueError(UNCLEAR)
        area = np.s_[group["y0"]:group["y1"], left:right]
        pixels = np.where(np.isin(labels[area], group["cids"]), alpha[area], 0)
        yield c, _clean(pixels)


def _remove_ruling(alpha):
    """Suppress repeated, pale, page-spanning rules. Preserve dark crossing ink."""
    if alpha.shape[1] < 180:
        return alpha
    pale = (alpha >= 22) & (alpha < 155)
    rows = pale.mean(axis=1) >= .60
    starts = np.flatnonzero(rows & ~np.r_[False,rows[:-1]])
    stops = np.flatnonzero(rows & ~np.r_[rows[1:],False]) + 1
    thin = [(a,b) for a,b in zip(starts, stops) if b-a <= max(4, len(rows)//240)]
    if len(thin) < 2:
        return alpha
    clean = alpha.copy()
    for a,b in thin:
        strip = clean[max(0,a-1):b+1]
        strip[strip < 155] = 0
    return clean


def _rows(image, plan):
    crop = _rect(plan.get("crop", [0, 0, 1, 1]), image.size, normalized=True)
    alpha = _remove_ruling(_mask(image.crop(crop)))
    binary = alpha >= 30
    if np.count_nonzero(binary[:, 1:] != binary[:, :-1]) > 300_000:
        raise ValueError("照片杂点过多，请裁切或改用逐字框。")
    labels, components = label_connected_components_8(binary)
    visible = [c for c in components if c["area"] >= 6]
    if not visible or len(visible) > 5000:
        raise ValueError(UNCLEAR)
    groups = _row_groups(visible, len(plan["rows"]))
    pairs = []
    for line, (group, chars) in enumerate(zip(groups, plan["rows"]), 1):
        try:
            pairs.extend(_slice_row(group, chars, labels, alpha))
        except ValueError as exc:
            raise ValueError(f'第 {line} 行，{exc}') from exc
    return pairs


def _metrics(char, mask):
    if len(char) > 1:
        baseline = 60 if any(c.isupper() or c in "bdfhklt'" for c in char) else 44
        height = baseline + (14 if any(c in "gjpqy" for c in char) else 0)
        width = min(800, max(6, round(height*mask.width/mask.height)))
        return [width, height, baseline, width+8]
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
    side = 180 if len(char) == 1 else min(480, round(180*max(mask.size)/mask.height))
    _fit(mask, side).save(stream, "PNG")
    record = {"png": base64.b64encode(stream.getvalue()).decode("ascii"),
              "metrics": _metrics(char, mask)}
    decode(record)
    return record


def _review(pairs, out):
    w, h = REVIEW_CELL
    font = sheets.load_ui_font(16)
    words = [label for label, _ in pairs if len(label) > 1]
    if words:
        w = max(280, 16+max(round(font.getlength("256  " + label)) for label in words))
    cols = min(4 if words else 8, len(pairs))
    canvas = Image.new("RGB", (cols*w, ((len(pairs)+cols-1)//cols)*h), "white")
    draw = ImageDraw.Draw(canvas)
    for i, (char, mask) in enumerate(pairs):
        x, y = i % cols*w, i // cols*h
        label = f"{i+1}  {char}" if len(char)>1 else f"{i+1}  {char}  U+{ord(char):04X}"
        draw.text((x+5, y+4), label, fill="#384757", font=font)
        if len(char) > 1:
            ratio = min((w-20)/mask.width, 106/mask.height)
            tile = ImageOps.invert(_fit(mask, round(max(mask.size)*ratio)))
            canvas.paste(tile, (x+(w-tile.width)//2, y+32+(106-tile.height)//2))
        else:
            canvas.paste(_fit(mask, 106, padded=True), (x+(w-110)//2, y+32))
    canvas.save(out / "review.png")


def _variants(masks):
    """Preserve both ends and sample uniformly across the reviewed writing order."""
    if len(masks) <= MAX_VARIANTS:
        return masks
    return [masks[round(i * (len(masks)-1) / (MAX_VARIANTS-1))] for i in range(MAX_VARIANTS)]


def capture(photo: Path, spec: Path, out: Path) -> dict:
    """Prepare a new candidate folder. Review the sheet before importing ink.json."""
    if out.exists() or out.is_symlink():
        raise FileExistsError("采样目录已存在，请使用新目录。")
    plan = _read_plan(spec)
    image = _open_photo(photo)
    if 'sheet' in plan:
        pairs = _sheet(image, plan['sheet'])
    else:
        pairs = _boxed(image, plan["boxes"]) if "boxes" in plan else _rows(image, plan)
    masks = {}
    for char, mask in pairs:
        masks.setdefault(char, []).append(mask)
    glyphs = {char:[_record(char,m) for m in _variants(group)] for char,group in masks.items()}
    kept = sum(map(len, glyphs.values()))
    dropped = len(pairs)-kept
    warnings = ([f"同一标签最多保留 {MAX_VARIANTS} 个写法。已按书写顺序均匀取样，"
                 f"{dropped} 个写法未收入 ink.json，核对图仍含全部样本。"] if dropped else [])
    out.mkdir(parents=True, exist_ok=False)
    (out / "samples").mkdir()
    samples = [(c, m) for c, m in pairs if len(c)==1 and is_cjk(c)]
    for i, (c, mask) in enumerate(samples):
        sample = _fit(mask, 54, padded=True)
        ImageOps.expand(sample, border=5, fill=255).save(out / "samples" / f"{i+1:03}-{ord(c):04X}.png")
    _review(pairs, out)
    ink = out / "ink.json"
    with ink.open("x", encoding="utf8") as stream:
        json.dump({"version": 1, "glyphs": glyphs}, stream, ensure_ascii=False, separators=(",", ":"))
    return {"captured": len(pairs), "distinct": len(glyphs), "samples": len(samples),
            "kept_variants": kept, "dropped_variants": dropped, "warnings": warnings,
            "review": str(out / "review.png"), "ink": str(ink)}

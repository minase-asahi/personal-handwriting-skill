"""MIT portions of Elizhng/personal-handwriting, scripts/handwrite.py.
Commit 82317b1908d8f8805d5bbcc7141effc5ae777c90. See references/Elizhng-MIT.txt.
Selected image functions only. Local imports reduced.
"""
import math
import os
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

def is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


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
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def normalize_illumination_to_rgba(
    img: Image.Image,
    crop_norm: tuple[float, float, float, float] | None = None,
    hi: float = 0.80,
    lo: float = 0.44,
    max_dim: int = 4032,
) -> tuple[np.ndarray, Image.Image]:
    """
    Remove uneven lighting, shadows, and paper bleed-through.
    Returns (rgba_uint8_array, clean_rgb_image).
    """
    gray = img.convert("L")
    if crop_norm is not None:
        w0, h0 = gray.size
        x0, y0, x1, y1 = crop_norm
        gray = gray.crop((int(w0 * x0), int(h0 * y0), int(w0 * x1), int(h0 * y1)))

    w, h = gray.size
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        gray = gray.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        w, h = gray.size

    small = gray.resize((max(1, w // 16), max(1, h // 16)), Image.Resampling.BILINEAR)
    bg_small = small.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(4))
    bg = np.asarray(bg_small.resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)

    g = np.asarray(gray, dtype=np.float32)
    reflectance = np.clip(g / np.maximum(bg, 30.0), 0.0, 1.0)
    alpha = np.clip((hi - reflectance) / max(1e-5, hi - lo) * 255.0, 0.0, 255.0).astype(np.uint8)

    shade = np.clip(reflectance / max(1e-5, hi) * 38.0, 12.0, 42.0).astype(np.uint8)
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, 0] = shade
    rgba[:, :, 1] = np.clip(shade.astype(np.int16) + 2, 0, 255).astype(np.uint8)
    rgba[:, :, 2] = np.clip(shade.astype(np.int16) + 4, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = alpha

    clean_rgb = Image.fromarray(255 - alpha).convert("RGB")
    return rgba, clean_rgb


def label_connected_components_8(mask_bool: np.ndarray):
    """Fast scanline run-length 8-connected components on a 2D boolean mask."""
    H, W = mask_bool.shape
    parent = [0]
    runs = []
    prev_row_runs = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for y in range(H):
        row = mask_bool[y]
        if not row.any():
            prev_row_runs = []
            continue
        padded = np.empty(W + 2, dtype=np.uint8)
        padded[0] = 0
        padded[1:-1] = row
        padded[-1] = 0
        diffs = np.diff(padded.view(np.int8))
        starts = np.flatnonzero(diffs == 1)
        ends = np.flatnonzero(diffs == -1)

        cur_runs = []
        p_idx = 0
        n_prev = len(prev_row_runs)
        for sx, ex in zip(starts.tolist(), ends.tolist()):
            while p_idx < n_prev and prev_row_runs[p_idx][1] < sx:
                p_idx += 1
            lbl = 0
            k = p_idx
            while k < n_prev and prev_row_runs[k][0] <= ex:
                plbl = prev_row_runs[k][2]
                if lbl == 0:
                    lbl = plbl
                else:
                    union(lbl, plbl)
                k += 1
            if lbl == 0:
                lbl = len(parent)
                parent.append(lbl)
            runs.append((y, sx, ex, lbl))
            cur_runs.append((sx, ex, lbl))
        prev_row_runs = cur_runs

    if not runs:
        return np.zeros((H, W), dtype=np.int32), []

    remap = {}
    next_id = 1
    label_img = np.zeros((H, W), dtype=np.int32)
    stats = {}
    for y, sx, ex, plbl in runs:
        root = find(plbl)
        cid = remap.get(root)
        if cid is None:
            cid = next_id
            remap[root] = cid
            next_id += 1
            stats[cid] = [sx, y, ex, y + 1, ex - sx]
        else:
            st = stats[cid]
            if sx < st[0]:
                st[0] = sx
            if y < st[1]:
                st[1] = y
            if ex > st[2]:
                st[2] = ex
            if y + 1 > st[3]:
                st[3] = y + 1
            st[4] += ex - sx
        label_img[y, sx:ex] = cid

    comps = [
        {"id": cid, "bbox": (x0, y0, x1, y1), "w": x1 - x0, "h": y1 - y0, "area": area}
        for cid, (x0, y0, x1, y1, area) in stats.items()
    ]
    return label_img, comps

def generate_missing_grid_sheets(missing_chars: list[str], grid_dir: str) -> list[str]:
    os.makedirs(grid_dir, exist_ok=True)
    if not missing_chars:
        return []
    cjk_m = [c for c in missing_chars if is_cjk(c)]
    sym_m = [c for c in missing_chars if not is_cjk(c)]
    chars = cjk_m + sym_m

    W, H = 1654, 2339  # A4 200 DPI
    cols, rows = 12, 14
    per_page = cols * rows
    n_pages = math.ceil(len(chars) / per_page)

    margin_x, margin_top, margin_bottom = 105, 155, 95
    cell_w = (W - 2 * margin_x) / cols
    cell_h = (H - margin_top - margin_bottom) / rows
    label_h = int(cell_h * 0.24)

    font_title = load_ui_font(30)
    font_hint = load_ui_font(19)
    font_label = load_ui_font(24)

    out_paths = []
    page_imgs = []
    for p_idx in range(n_pages):
        img = Image.new("RGB", (W, H), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        title = f"Missing Handwriting Glyphs ({len(chars)} chars, Page {p_idx + 1}/{n_pages})"
        draw.text((margin_x, 42), title, fill=(25, 25, 25), font=font_title)
        draw.text(
            (margin_x, 86),
            "Write each character neatly inside its box with a black gel pen; photograph flat under even lighting.",
            fill=(90, 90, 90),
            font=font_hint,
        )
        # Corner fiducials
        for fx, fy in ((62, 112), (W - 62, 112), (62, H - 62), (W - 62, H - 62)):
            draw.rectangle([fx - 14, fy - 14, fx + 14, fy + 14], fill=(20, 20, 20))

        chunk = chars[p_idx * per_page : (p_idx + 1) * per_page]
        for idx, ch in enumerate(chunk):
            r, c = divmod(idx, cols)
            x0 = int(round(margin_x + c * cell_w))
            y0 = int(round(margin_top + r * cell_h))
            x1 = int(round(margin_x + (c + 1) * cell_w))
            y1 = int(round(margin_top + (r + 1) * cell_h))
            draw.rectangle([x0, y0, x1, y1], outline=(190, 190, 190), width=2)
            draw.line([x0, y0 + label_h, x1, y0 + label_h], fill=(215, 215, 215), width=1)
            draw.text((x0 + 8, y0 + 3), ch, fill=(70, 70, 70), font=font_label)

        out_png = os.path.join(grid_dir, f"missing_grid_p{p_idx + 1}.png")
        img.save(out_png)
        out_paths.append(out_png)
        page_imgs.append(img)

    if page_imgs:
        pdf_path = os.path.join(grid_dir, "missing_grid.pdf")
        page_imgs[0].save(pdf_path, save_all=True, append_images=page_imgs[1:], resolution=200.0)
        out_paths.append(pdf_path)
    return out_paths


def find_strip_peaks(proj: np.ndarray, expected_n: int) -> list[int]:
    H = len(proj)
    k = max(5, min(21, H // max(1, expected_n * 6)))
    sm = np.convolve(proj.astype(np.float32), np.ones(k) / k, mode="same")
    min_sep = max(28, int(H / (expected_n * 1.65)))
    order = np.argsort(-sm)
    peaks = []
    for y in order.tolist():
        if sm[y] < 1.0:
            break
        if all(abs(y - p) >= min_sep for p in peaks):
            peaks.append(y)
            if len(peaks) == expected_n:
                break
    peaks.sort()
    if len(peaks) != expected_n:
        # Fallback to evenly spaced peaks if a strip has blank rows
        step = H / float(expected_n)
        return [int(round((i + 0.5) * step)) for i in range(expected_n)]
    return peaks


def cluster_row_components(comps: list[dict], target_count: int, row_h: float) -> list[dict]:
    kept = []
    for c in comps:
        if c["area"] < 6:
            continue
        kept.append({
            "cids": [c["id"]],
            "x0": c["bbox"][0],
            "y0": c["bbox"][1],
            "x1": c["bbox"][2],
            "y1": c["bbox"][3],
            "area": c["area"],
        })
    kept.sort(key=lambda item: item["x0"])

    def merge_two(a: dict, b: dict) -> dict:
        return {
            "cids": a["cids"] + b["cids"],
            "x0": min(a["x0"], b["x0"]),
            "y0": min(a["y0"], b["y0"]),
            "x1": max(a["x1"], b["x1"]),
            "y1": max(a["y1"], b["y1"]),
            "area": a["area"] + b["area"],
        }

    # First merge horizontally overlapping components (e.g. top/bottom radicals, i/j dots)
    merged = True
    while merged and len(kept) > target_count:
        merged = False
        best_idx = -1
        best_score = 1e9
        for i in range(len(kept) - 1):
            a, b = kept[i], kept[i + 1]
            gap = b["x0"] - a["x1"]
            combined_w = max(a["x1"], b["x1"]) - min(a["x0"], b["x0"])
            if gap <= 0:
                score = gap - 1000.0
            else:
                # Penalize creating an overly wide cluster
                width_pen = max(0.0, combined_w - row_h * 1.15) * 2.5
                score = gap + width_pen
            if score < best_score:
                best_score = score
                best_idx = i
        if best_idx >= 0:
            kept[best_idx] = merge_two(kept[best_idx], kept[best_idx + 1])
            del kept[best_idx + 1]
            merged = True
    return kept

"""Build an offline SDT stroke bank from reviewed single-glyph PNGs."""
import argparse
import gzip
import hashlib
from io import BytesIO
import json
from pathlib import Path
import pickletools
import sys

import numpy as np
from PIL import Image, ImageOps
from sdt import decode
from runtime import (CHECKPOINT_SHA, TILES_SHA, CONTENT_SHA, MAX_REFERENCES, verified_bytes,
                     reference_warnings, sample_label)

COUNT = 6763


def literals(data):
    """Extract only text and byte literals, never instantiate objects from a pickle."""
    chars, pixels = [], []
    for op, value, _ in pickletools.genops(data):
        if op.name == "SHORT_BINUNICODE" and len(value) == 1 and "\u4e00" <= value <= "\u9fff":
            chars.append(ord(value))
        if op.name == "BINBYTES" and len(value) == 4096:
            pixels.append(value)
    return chars, np.frombuffer(b"".join(pixels), dtype=np.uint8).reshape(-1,64,64)


def templates(model_root):
    npz = model_root / "templates.npz"
    if npz.exists():
        blob = verified_bytes(npz, TILES_SHA, 2_000_000)
        with np.load(BytesIO(blob), allow_pickle=False) as packed:
            chars, pixels = packed["unicode"], packed["pixels"]
    else:
        data = verified_bytes(model_root / "Chinese_content.pkl", CONTENT_SHA, 30_000_000)
        chars, pixels = literals(data)
    if len(set(chars)) != COUNT or len(chars) != COUNT or pixels.shape != (COUNT,64,64):
        raise ValueError("Expected 6763 unique template tiles")
    return {chr(int(key)): tile for key, tile in zip(chars, pixels, strict=True)}


def targets(tiles, preview):
    if preview is None:
        chars = sorted(tiles)
        gray = np.stack([tiles[c] for c in chars]).astype('float32') / 255
        order = np.argsort((1. - gray).sum(axis=(1, 2)), kind='stable')
        return ''.join(chars[i] for i in order)
    text = "".join(dict.fromkeys(c for c in preview if not c.isspace()))
    unknown = "".join(c for c in text if c not in tiles)
    if unknown or not 1 <= len(text) <= 96:
        raise ValueError("Preview needs 1–96 GB2312 Chinese characters. Unknown: " + unknown[:32])
    return text


def hairline(gray):
    """Zhang-Suen thinning for the contrast expected by SDT."""
    cur = np.pad((gray < 0.56).astype("uint8"), 1)
    for _ in range(40):
        before = cur.sum()
        for step in (0,1):
            ring = [cur[:-2,1:-1],cur[:-2,2:],cur[1:-1,2:],cur[2:,2:],
                    cur[2:,1:-1],cur[2:,:-2],cur[1:-1,:-2],cur[:-2,:-2]]
            n,e,s,w = ring[::2]
            neighbors = sum(ring)
            trans = sum((v==0).astype(np.uint8)*u for v,u in zip(ring,ring[1:]+ring[:1]))
            a,b = (n*e*s,e*s*w) if step == 0 else (n*e*w,n*s*w)
            keep = ~((a==0)&(b==0)&(neighbors>=2)&(neighbors<=6)&(trans==1))
            cur[1:-1,1:-1] *= keep
        if before == cur.sum():
            break
    return 1. - cur[1:-1,1:-1].astype("float32")


def read_gray(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
        raise ValueError("Use regular, cropped PNG samples")
    with Image.open(path,formats=["PNG"]) as image:
        if image.width * image.height > 4_000_000 or min(image.size) < 8:
            raise ValueError("Expected a single cropped character")
        rgba = image.convert("RGBA")
        gray = Image.alpha_composite(Image.new("RGBA",image.size,"white"),rgba).convert("L")
    if gray.size == (128,128):
        # Canonical training tiles already include their margins.
        gray = gray.resize((64,64), Image.Resampling.LANCZOS)
    elif gray.size != (64,64):
        mask = gray.point(lambda p: 255 if p < 143 else 0)
        gray = ImageOps.pad(gray.crop(mask.getbbox()), (54,54), color=255)
        gray = ImageOps.expand(gray, 5, 255)
    pixels = np.asarray(gray, dtype="float32") / 255
    if not 8 <= np.count_nonzero(pixels < .56) <= 2200:
        raise ValueError("Blank or overfilled sample: " + path.name)
    return pixels


def read_sample(path):
    thin = hairline(read_gray(path))
    if np.count_nonzero(thin < .5) < 2:
        raise ValueError("Unusable sample: " + path.name)
    return thin


def usable_samples(folder):
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("请指定普通汉字样本目录。")
    selected = {}
    for path in sorted(p for p in folder.iterdir() if p.suffix.lower() == ".png"):
        label = sample_label(path)
        if not label or label in selected:
            continue
        try:
            selected[label] = read_sample(path)
        except (ValueError, OSError, Image.DecompressionBombError):
            continue
        if len(selected) == MAX_REFERENCES:
            break
    return selected


def references(folder):
    selected = usable_samples(folder)
    if not selected:
        raise ValueError("需要清晰的单字 PNG，请使用汉字或 Unicode 码位作为文件名。")
    order = sorted(selected, key=lambda c: hashlib.sha256(('train300|' + c).encode()).digest())
    return (np.stack([selected[c] for c in order]) * .88 + .12).astype("float32")


def encode(seq):
    if (seq.ndim != 2 or seq.shape[1] != 5 or seq.shape[0] > 240
            or not np.isfinite(seq).all()):
        raise ValueError("Invalid SDT sequence")
    stops = np.where(seq[:,4] > .5)[0]
    if not len(stops):
        raise ValueError("Incomplete SDT sequence")
    trace = seq[:int(stops[0])]
    points = np.cumsum(np.r_[np.zeros((1,2)),trace[:,:2]], axis=0)
    extent = np.ptp(points, axis=0)
    if max(extent) < 1e-5:
        raise ValueError("Degenerate SDT sequence")
    scaled = (points-points.min(axis=0)-extent/2)*(224/max(extent))+128
    lines = np.split(np.round(scaled*2).astype(int),np.where(trace[:,3]>.5)[0]+2)
    paths = [a.flatten().tolist() for a in lines if len(a)]
    decode(paths)
    return paths


def collect(chars, predict, batch):
    """Retry truncated traces in smaller groups with a longer decoder window."""
    if not 1 <= batch <= 32:
        raise ValueError("Batch must be in 1–32")
    records = {}
    for size, limit in ((batch,120),(min(3,batch),180),(1,240)):
        todo = "".join(c for c in chars if c not in records)
        for start in range(0,len(todo),size):
            group = todo[start:start+size]
            for char, seq in zip(group,predict(group,limit),strict=True):
                try:
                    records[char] = encode(seq)
                except ValueError:
                    if limit == 240:
                        raise ValueError(f"Unresolved SDT character: {char}") from None
            if start % (size*8) == 0 or start + size >= len(todo):
                print(f"SDT {len(records)}/{len(chars)}",file=sys.stderr,flush=True)
    return records


def predictor(root, refs, tiles, device):
    """Load only the pinned model, never execute code from the runtime directory."""
    import torch
    from sdt_core.model import SDT_Generator
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA unavailable. Use --device cpu or check your PyTorch build")
    if device == "cpu":
        torch.set_num_threads(min(4, torch.get_num_threads()))
    weights = verified_bytes(root/"checkpoint-iter199999.pth",CHECKPOINT_SHA,275_000_000)
    state = torch.load(BytesIO(weights),map_location="cpu",weights_only=True)
    torch.manual_seed(7)
    model = SDT_Generator()
    model.load_state_dict(state,strict=True)
    del state, weights
    model.eval().to(device)
    style = torch.from_numpy(refs[:,None]).unsqueeze(0).to(device)
    hardware = torch.cuda.get_device_name() if device == "cuda" else "CPU"
    print(f"Device: {hardware}; references: {len(refs)}",file=sys.stderr,flush=True)

    from sdt_fast import decoder
    run = decoder(model, style)

    def attempt(chars, limit):
        pixels = np.stack([tiles[c] for c in chars]).astype("float32")/255
        batch = torch.from_numpy(pixels[:,None]).to(device)
        with torch.inference_mode():
            return run(batch, limit).cpu().numpy()

    def infer(chars, limit):
        try:
            return attempt(chars, limit)
        except torch.cuda.OutOfMemoryError:
            if device != "cuda" or len(chars) < 2:
                raise
        torch.cuda.empty_cache()
        mid = len(chars) // 2
        return np.concatenate([infer(chars[:mid], limit), infer(chars[mid:], limit)])
    infer.device = device
    return infer


def generate(args):
    if args.out.exists() or args.out.is_symlink():
        raise ValueError("Choose a new output path")
    if not 1 <= args.batch <= 32:
        raise ValueError("Batch must be in 1–32")
    root = args.runtime / "model"
    refs = references(args.samples)
    tiles = templates(root)
    chars = targets(tiles,args.preview)
    predict = predictor(root,refs,tiles,args.device)
    records = collect(chars,predict,args.batch)
    doc = {"format":"sdt-pen-v1","width":25,"glyphs":records}
    raw = json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf8")
    data = gzip.compress(raw,compresslevel=9,mtime=0)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with args.out.open("xb") as stream:
        stream.write(data)
    return {"characters":len(records),"device":predict.device,"preview":args.preview is not None,
            "references":len(refs), "warnings":reference_warnings(len(refs)),
            "sha256":hashlib.sha256(data).hexdigest()}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--runtime",type=Path,required=True)
    cli.add_argument("--samples",type=Path,required=True)
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--preview",help="Limit to 1–96 distinct GB2312 Han characters")
    cli.add_argument("--batch",type=int,default=8)
    cli.add_argument("--device",choices=("auto","cpu","cuda"),default="auto")
    args = cli.parse_args(argv)
    try:
        print(json.dumps(generate(args)))
        return 0
    except (OSError,ValueError,RuntimeError,ImportError,Image.DecompressionBombError) as err:
        print(f"SDT build failed: {err}",file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

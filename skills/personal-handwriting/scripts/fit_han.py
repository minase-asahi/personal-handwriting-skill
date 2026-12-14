"""Learn a small image-supervised pen model over frozen, precomputed SDT paths."""
import math

import numpy as np
import torch

import generate_sdt
import sdt
import stroke
from runtime import MAX_REFERENCES, usable_han

SEED = 303
EXPORT_BATCH = 64


def _device(name):
    if name == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if name not in ("cpu", "cuda") or (name == "cuda" and not torch.cuda.is_available()):
        raise ValueError("Choose an available training device")
    return name


def _flat(path):
    if (not isinstance(path, (tuple, list))
            or any(not isinstance(line, (tuple, list)) for line in path)
            or sum(map(len, path)) > stroke.MAX_POINTS):
        raise ValueError("Invalid SDT path")
    if any(not isinstance(pt, (tuple, list)) or len(pt) != 2 for line in path for pt in line):
        raise ValueError("Invalid SDT point")
    lines = [[axis for pt in line for axis in pt] for line in path]
    sdt.decode(lines)
    return lines


def _check(refs, generated):
    if not 1 <= len(refs) <= MAX_REFERENCES:
        raise ValueError(f"Use 1–{MAX_REFERENCES} distinct, reviewed Han samples")
    if not 1 <= len(generated) <= generate_sdt.COUNT or not refs.keys() <= generated.keys():
        raise ValueError("Training samples must have matching SDT paths")
    if any(not isinstance(k, str) or not usable_han(k) for k in generated):
        raise ValueError("Expected GB2312 Han characters")


def _samples(refs, generated, device):
    keys = sorted(refs)
    # Keep measured ink thickness for supervision; SDT's thinned inputs lose this signal.
    gray = np.stack([generate_sdt.read_gray(refs[key]) for key in keys])
    target = torch.as_tensor(1. - gray[:, None], device=device, dtype=torch.float32)
    paths = stroke.pack([_flat(generated[key]) for key in keys], device)
    return paths, target


def _epoch(net, data, batch, optimizer=None):
    paths, target = data
    n = len(target)
    order = torch.randperm(n) if optimizer is not None else torch.arange(n)
    total = torch.zeros((), device=target.device)
    for sample in order.split(batch):
        indices = sample.to(target.device)
        vectors = tuple(x[indices] for x in paths)
        term = stroke.objective(net, vectors, target[indices])
        if optimizer is not None:
            optimizer.zero_grad(set_to_none=True)
            term.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), .5, error_if_nonfinite=True)
            optimizer.step()
        total = total + term.detach() * len(indices)
    value = float(total / n)
    if not math.isfinite(value):
        raise ValueError("Training produced a non-finite loss")
    return value


def _run(data, device):
    n = len(data[1])
    batch = min(n, 12 if device == "cuda" else 8)
    steps = math.ceil(n / batch)
    epochs = max(5, min(16, math.ceil(24 / steps)))
    net = stroke.Pen().to(device)
    optimizer = torch.optim.AdamW(net.parameters(), lr=.004, weight_decay=.01)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, epochs, eta_min=.00018)
    with torch.no_grad():
        before = _epoch(net, data, batch)
    for _ in range(epochs):
        _epoch(net, data, batch, optimizer)
        schedule.step()
    with torch.no_grad():
        after = _epoch(net, data, batch)
    if not torch.isfinite(net.affine).all() or not net.head[-1].weight.detach().abs().sum() > 0:
        raise ValueError("Pen adaptation did not update its weights")
    report = dict(train_count=n, epochs=epochs, steps=epochs*steps, batch=batch,
                  device=device, loss_before=before, loss_after=after)
    return net.eval(), report


def _encode(pts, radii, lines):
    """Produce legacy fixed-width coordinates and richer pressure data from one prediction."""
    if not np.isfinite(pts).all() or not np.isfinite(radii).all():
        raise ValueError("Pen adaptation produced non-finite output")
    lo = (pts - radii[:, None]).min(0)
    hi = (pts + radii[:, None]).max(0)
    scale = min(1., .97 / max(hi - lo))
    shift = np.minimum(np.maximum(np.zeros(2), .014 - lo*scale), .985 - hi*scale)
    raw = np.column_stack((pts*scale + shift, radii*scale))
    rich = np.rint(1024 * raw).astype(int)
    extent = np.ptp(pts, 0)
    if max(extent) < .01:
        raise ValueError("Degenerate adapted glyph")
    fixed = np.rint((pts - pts.min(0) - extent/2) * (448/max(extent)) + 256).astype(int)
    cuts = np.cumsum([len(line)//2 for line in lines])[:-1]
    legacy = sdt.decode([part.flatten().tolist() for part in np.split(fixed, cuts)])
    return legacy, [part.tolist() for part in np.split(rich, cuts)]


@torch.inference_mode()
def _export(net, generated, device):
    keys = list(generated)
    fixed, rich = {}, {}
    for start in range(0, len(keys), EXPORT_BATCH):
        group = keys[start:start + EXPORT_BATCH]
        lines = [_flat(generated[c]) for c in group]
        batch = stroke.pack(lines, device)
        points, radii = (v.cpu().numpy() for v in net(batch))
        for i, key in enumerate(group):
            length = sum(map(len, lines[i])) // 2
            fixed[key], rich[key] = _encode(points[i, :length], radii[i, :length], lines[i])
    return fixed, rich


def fit(refs, generated, device="auto"):
    """Fit every selected key once per epoch. Return data only, never photos or checkpoints."""
    _check(refs, generated)
    device = _device(device)
    data = _samples(refs, generated, device)
    # All randomness happens on CPU for initialization and shuffling.
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(SEED)
        net, report = _run(data, device)
    fixed, rich = _export(net, generated, device)
    return fixed, rich, report

"""Learn a small image-supervised pen model over frozen, precomputed SDT paths."""
import math
from pathlib import Path

import numpy as np
import torch

import generate_sdt
import sdt
import stroke
from runtime import MAX_REFERENCES, usable_han

SEED = 1300
BATCH = 12
EPOCHS = 40
VALIDATION_LIMIT = 24
TEST_LIMIT = 40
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


def _check(refs, generated, validation, test):
    groups = (refs, validation, test)
    if not all(isinstance(row, dict) for row in (*groups, generated)):
        raise ValueError("Expected character dictionaries")
    if not 1 <= len(refs) <= MAX_REFERENCES:
        raise ValueError(f"Use 1–{MAX_REFERENCES} distinct, reviewed Han samples")
    if len(validation) > VALIDATION_LIMIT or len(test) > TEST_LIMIT:
        raise ValueError("Use at most 24 validation and 40 test samples")
    keys = refs.keys() | validation.keys() | test.keys()
    if len(keys) != sum(map(len, groups)):
        raise ValueError("Training, validation and test characters must be disjoint")
    if not 1 <= len(generated) <= generate_sdt.COUNT or not keys <= generated.keys():
        raise ValueError("Every sample must have matching SDT paths")
    if any(not isinstance(k, str) or not usable_han(k) for k in generated):
        raise ValueError("Expected GB2312 Han characters")


def _target(path):
    if not isinstance(path, Path):
        raise ValueError("Expected a reviewed sample file")
    # Reconstruct the original 8-bit intensities before inversion. SDT's thinned
    # inputs discard the measured ink thickness used here for supervision.
    gray = np.rint(generate_sdt.read_gray(path) * 255.)
    return (255. - gray) / 255.


def _datasets(groups, generated, device):
    # Keep the split order supplied by the selector so seeded shuffles are reproducible.
    pixels = {key: _target(path) for group in groups for key, path in group.items()}
    if len({a.tobytes() for a in pixels.values()}) != len(pixels):
        raise ValueError("Duplicate sample images in the supplied splits")

    def pack(group):
        if not group:
            return None
        values = np.stack([pixels[key] for key in group])
        paths = stroke.pack([_flat(generated[key]) for key in group], device)
        return paths, torch.as_tensor(values[:, None], device=device)

    return tuple(map(pack, groups))


def _freeze(net):
    return {k: v.detach().cpu().clone() for k, v in net.state_dict().items()}


@torch.no_grad()
def _scores(net, data):
    paths, target = data
    def measure(ids):
        batch = stroke.take(paths, ids)
        prediction = stroke.ink(*net(batch), batch[1], target.size(-1), batch[-1])
        return stroke.compare(prediction, target[ids])

    order = torch.arange(len(target), device=target.device)
    scores = torch.cat([measure(i) for i in order.split(BATCH)]).cpu()
    if not torch.isfinite(scores).all():
        raise ValueError("Non-finite overlap scores")
    return scores


def _average(values):
    return [round(float(x), 6) for x in values.mean(0)]


def _epoch(net, data, optimizer=None, first=False):
    paths, target = data
    shuffle = torch.randperm if optimizer is not None else torch.arange
    order = shuffle(len(target), device=target.device)
    total = torch.zeros(2, device=target.device)
    for i, ids in enumerate(order.split(BATCH)):
        if optimizer is not None:
            optimizer.zero_grad(set_to_none=True)
        term = stroke.objective(net, stroke.take(paths, ids), target[ids])
        grad = term.new_zeros(())
        if optimizer is not None:
            term.backward()
            grad = torch.nn.utils.clip_grad_norm_(net.parameters(), .5, error_if_nonfinite=True)
            optimizer.step()
            if first and i == 0:
                _check_step(net, target.device)
        total = total + torch.stack((term.detach(), grad.detach())) * len(ids)
    loss, norm = (total / len(order)).tolist()
    if not math.isfinite(loss) or not math.isfinite(norm):
        raise ValueError("Training produced non-finite statistics")
    return dict(seen=len(order), loss=loss, grad=norm)


def _check_step(net, device):
    if not net.head[-1].weight.detach().abs().sum().item() > 0:
        raise ValueError("Pen adaptation did not update its weights")
    if device.type == "cuda" and round(torch.cuda.max_memory_allocated(device) / 2**20) > 6144:
        raise RuntimeError("Training exceeded the 6144 MiB CUDA memory guard")


def _train(net, train, validation):
    optimizer = torch.optim.AdamW(net.parameters(), lr=.004, weight_decay=.01)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, EPOCHS, eta_min=.00018)
    before = _average(_scores(net, validation)) if validation else None
    best, step, chosen, history = -1., EPOCHS, None, []
    for epoch in range(1, EPOCHS + 1):
        stats = _epoch(net, train, optimizer, first=epoch == 1)
        scores = _scores(net, validation) if validation else None
        metric = float(scores.mean()) if validation else None
        if validation and metric > best:
            best, step, chosen = metric, epoch, _freeze(net)
        history.append(dict(epoch=epoch, **stats, val=_average(scores) if validation else None,
                            score=metric))
        schedule.step()
    if chosen is not None:
        net.load_state_dict(chosen, strict=True)
    return dict(val_before=before, val_after=_average(_scores(net, validation)) if validation else None,
                best_epoch=step, history=history,
                selection="validation_mean_dice" if validation else "last_epoch_no_validation")


def _test_once(net, test):
    # Evaluate held-out characters only after checkpoint selection. Compare the
    # same frozen SDT trajectories before and after fitting the pen model.
    baseline = stroke.Pen().to(test[1].device)
    frozen, adapted = _scores(baseline, test), _scores(net, test)
    return dict(frozen=_average(frozen), adapted=_average(adapted),
                wins_vs_frozen=int((adapted.mean(1) > frozen.mean(1)).sum()))


def _run(train, validation, test, device):
    net = stroke.Pen().to(device)
    start = _freeze(net)
    with torch.no_grad():
        before = _epoch(net, train)["loss"]
    result = _train(net, train, validation)
    delta = sum((v - start[k]).square().sum().item() for k, v in _freeze(net).items()) ** .5
    if not math.isfinite(delta) or delta <= 0:
        raise ValueError("Invalid pen checkpoint update")
    with torch.no_grad():
        after = _epoch(net, train)["loss"]
    n = len(train[1])
    steps = math.ceil(n / BATCH)
    report = dict(**result, train_count=n, validation_count=len(validation[1]) if validation else 0,
                  test_count=len(test[1]) if test else 0, test=_test_once(net, test) if test else None,
                  epochs=EPOCHS, seed=SEED, steps_per_epoch=steps, steps=EPOCHS*steps, batch=BATCH,
                  params=sum(p.numel() for p in net.parameters()), delta_l2=delta,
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


def fit(refs, generated, device="auto", *, validation=None, test=None):
    """Fit only refs. Validation chooses the checkpoint, test measures unseen overlap once."""
    validation = {} if validation is None else validation
    test = {} if test is None else test
    _check(refs, generated, validation, test)
    device = _device(device)
    cuda = device == "cuda"
    if cuda:
        torch.cuda.reset_peak_memory_stats()
    data = _datasets((refs, validation, test), generated, device)
    with torch.random.fork_rng(devices=[torch.cuda.current_device()] if cuda else []):
        torch.random.default_generator.manual_seed(SEED)
        if cuda:
            torch.cuda.manual_seed(SEED)
        net, report = _run(*data, device)
    # Match the accepted CPU export path even when the adapter was fit on CUDA.
    fixed, rich = _export(net.cpu(), generated, "cpu")
    return fixed, rich, report

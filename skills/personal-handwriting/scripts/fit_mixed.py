"""Fit non-Han ink in memory. Inference uses only generic masks and fitted weights."""
import re
import string

from PIL import Image
import fit_latin
import profiles
import typeset


def usable(entry):
    return typeset.decode(entry).mask.getextrema()[1] > 28


def _inputs(inks, standard):
    pairs, latin = [], []
    unusable = 0
    for key, entries in sorted(inks.items()):
        english = re.fullmatch(r"[A-Za-z]+(?:'[A-Za-z]+)*", key) is not None
        paired = len(key) == 1 and key in standard
        if not (paired or english):
            continue
        for entry in entries:
            if not usable(entry):
                unusable += 1
                continue
            if paired:
                pairs.append((key, entry))
            if english:
                latin.append((key, entry))
    return pairs, latin, unusable


def _canonical(record):
    import numpy as np
    import torch
    mask = typeset.decode(record).mask
    box = mask.point(lambda v: 255 if v > 28 else 0).getbbox()
    rescaled = mask.crop(box).resize((36, 36), Image.Resampling.LANCZOS)
    core = torch.tensor(np.asarray(rescaled, dtype=np.float32)/255.)
    return torch.nn.functional.pad(core[None], (6, 6, 6, 6))


def _network():
    """Small identity-initialized network predicting slant, local flow and pen pressure."""
    from torch import nn
    net = nn.Sequential(
        nn.Conv2d(1, 8, 5, 2, 2), nn.SiLU(),
        nn.Conv2d(8, 12, 3, 2, 1), nn.SiLU(),
        nn.Conv2d(12, 16, 3, 2, 1), nn.SiLU(),
        nn.Flatten(), nn.Linear(16*6*6, 32), nn.SiLU(),
        nn.Linear(32, 50), nn.Tanh())
    nn.init.zeros_(net[-2].weight)
    nn.init.zeros_(net[-2].bias)
    return net


def _warp(source, controls):
    import torch
    import torch.nn.functional as F
    height, width = source.shape[-2:]
    x = (torch.arange(width, device=source.device)+.5)*2/width-1
    y = (torch.arange(height, device=source.device)+.5)*2/height-1
    u, v = torch.meshgrid(x, y, indexing='xy')
    affine = torch.stack((.16*controls[:, 0, None, None]*v,
                          .08*controls[:, 1, None, None]*u), 1)
    local = F.interpolate(controls[:, 2:].reshape(-1, 3, 4, 4),
                          size=(height, width), mode='bilinear', align_corners=False)
    delta = .13*local[:, :2] + affine
    grid = torch.stack((u, v), -1)[None] + delta.permute(0, 2, 3, 1)
    ink = F.grid_sample(source, grid, align_corners=False)
    return ink + .9*local[:, 2:3]*ink*(1-ink), delta


def _loss(pred, delta, target):
    import torch.nn.functional as F
    def overlap(size):
        p, q = (F.avg_pool2d(v, size) for v in (pred, target))
        denom = (p.square() + q.square()).sum((1, 2, 3)) + 1e-7
        return ((2*p*q).sum((1, 2, 3))/denom).mean()
    dice = .2*overlap(1) + .4*overlap(3) + .4*overlap(6)
    smooth = sum(delta.diff(dim=i).square().mean() for i in (2, 3))
    return 1-dice + 1.15*delta.square().mean() + 22*smooth


def _train(pairs, standard, device):
    import torch
    net = _network().to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=.003, weight_decay=.02)
    inputs = {k:_canonical(standard[k][0]) for k in {key for key, _ in pairs}}
    targets = [_canonical(record) for _, record in pairs]
    for _ in range(8):
        for indices in torch.randperm(len(pairs)).split(32):
            ids = indices.tolist()
            x = torch.stack([inputs[pairs[i][0]] for i in ids]).to(device)
            y = torch.stack([targets[i] for i in ids]).to(device)
            opt.zero_grad(set_to_none=True)
            pred, delta = _warp(x, net(x))
            _loss(pred, delta, y).backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1., error_if_nonfinite=True)
            opt.step()
    return net.eval().cpu()


def _render(model, record):
    import numpy as np
    import torch
    mark = typeset.decode(record)
    w, h = mark.mask.size
    px, py = max(1, round(w/6)), max(1, round(h/6))
    raw = torch.tensor(np.asarray(mark.mask, dtype=np.float32)/255.)[None, None]
    native = torch.nn.functional.pad(raw, (px, px, py, py))
    pred, _ = _warp(native, model(_canonical(record)[None]))
    canvas = Image.fromarray((pred[0, 0].clamp(0, 1)*255).round().byte().numpy())
    box = canvas.point(lambda t: 255 if t > 12 else 0).getbbox()
    if box is None:
        raise ValueError('Model produced an empty mixed glyph.')
    tile = canvas.crop(box).resize((w, h), Image.Resampling.LANCZOS)
    sharp = tile.point(lambda t: min(255, max(0, round((t-112)*1.18+112))))
    return fit_latin.pack(sharp, record['metrics'])


def _verify(output, inks):
    for key, entries in output.items():
        decoded = [typeset.decode(r).mask for r in inks.get(key, [])]
        for record in entries:
            mask = typeset.decode(record).mask
            if any(mask.size == raw.size and mask.tobytes() == raw.tobytes() for raw in decoded):
                raise ValueError('Identical training mask detected in output.')
    return profiles.checked(output)


def _fit(pairs, latin, standard, device):
    import torch
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA requested but not available.')
    threads = torch.get_num_threads()
    try:
        torch.set_num_threads(min(threads, 2))
        with torch.random.fork_rng(devices=[] if device=='cpu' else [torch.cuda.current_device()]):
            torch.random.default_generator.manual_seed(143)
            if device == 'cuda':
                torch.cuda.manual_seed(143)
            model = _train(pairs, standard, device) if pairs else None
            with torch.inference_mode():
                transferred = {c:[_render(model, records[0])] for c, records in standard.items()
                               if model is not None and len(c)==1}
            english = fit_latin.fit(latin, device)
    finally:
        torch.set_num_threads(threads)
    singles = {k:v for k,v in english.items() if k in string.ascii_letters and len(k)==1}
    words = {k:v for k,v in english.items() if len(k)>1}
    return transferred | singles, words


def fit(inks, standard, device):
    """Return trained symbols, reconstructed words and counts only. No files are read or written."""
    if device not in ('cpu', 'cuda'):
        raise ValueError('Expected cpu or cuda.')
    pairs, latin, unusable = _inputs(inks, standard)
    extra, words = _fit(pairs, latin, standard, device) if pairs or latin else ({}, {})
    report = dict(paired_keys=len({k for k,_ in pairs}), paired_samples=len(pairs),
                  digit_samples=sum(k in string.digits for k,_ in pairs),
                  letter_samples=sum(len(k)==1 for k,_ in latin),
                  word_samples=sum(len(k)>1 for k,_ in latin),
                  generated=len(extra), latin_keys=len({k for k,_ in latin}),
                  latin_samples=len(latin), words=len(words), unusable=unusable)
    return _verify(extra, inks), _verify(words, inks), report

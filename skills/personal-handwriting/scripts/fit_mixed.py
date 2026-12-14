"""Fit non-Han ink in memory. Inference uses only generic masks and fitted weights."""
import random
import re
import string

from PIL import Image
import fit_latin
import profiles
import typeset


SEED, EPOCHS, BATCH = 143, 8, 32
LR, DECAY = .003, .02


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


def _similarity(pred, target):
    import torch.nn.functional as F
    def overlap(size):
        p, q = (F.avg_pool2d(v, size) for v in (pred, target))
        return (2*p*q).sum((1, 2, 3))/((p.square()+q.square()).sum((1, 2, 3))+1e-7)
    return .2*overlap(1) + .4*overlap(3) + .4*overlap(6)


def _loss(pred, delta, target):
    smooth = delta.diff(dim=2).square().mean()+delta.diff(dim=3).square().mean()
    return 1-_similarity(pred, target).mean()+1.15*delta.square().mean()+22*smooth


def _train(samples, held):
    import torch
    keys, x, y = samples
    torch.random.default_generator.manual_seed(SEED)
    mask = torch.tensor([k in held for k in keys])
    ids = torch.where(~mask)[0]
    model = _network()
    opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=DECAY)
    def score():
        with torch.no_grad():
            scores = torch.cat([_similarity(_warp(a, model(a))[0], b)
                                for a,b in zip(x.split(256), y.split(256), strict=True)])
        return float(scores[~mask].mean()), float(scores[mask].mean()) if held else None
    before, initial = score()
    for _ in range(EPOCHS):
        for group in ids[torch.randperm(len(ids))].split(BATCH):
            opt.zero_grad(set_to_none=True)
            pred, delta = _warp(x[group], model(x[group]))
            _loss(pred, delta, y[group]).backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            opt.step()
    after, final = score()
    return model.eval(), dict(fit_keys=len(set(keys)-held), holdout_keys=len(held),
                              samples=len(ids), before_fit=before, after_fit=after,
                              before_holdout=initial, after_holdout=final,
                              epochs=EPOCHS, steps=EPOCHS*((len(ids)+BATCH-1)//BATCH))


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


def _export(model, standard):
    import torch
    with torch.inference_mode():
        return {k:[_render(model, rows[0])] for k,rows in standard.items() if len(k)==1}


def _checks(out, standard):
    import numpy as np
    ratios = []
    for key, records in out.items():
        ref = typeset.decode(standard[key][0])
        mark = typeset.decode(records[0])
        if mark.mask.size != ref.mask.size or records[0]['metrics'] != standard[key][0]['metrics']:
            raise ValueError('Unexpected layout change in fitted glyph.')
        if mark.mask.tobytes() == ref.mask.tobytes():
            raise ValueError('Unchanged mixed glyph after training.')
        ratio = float(np.asarray(mark.mask).sum()/np.asarray(ref.mask).sum())
        if not .65 <= ratio <= 1.5 or mark.mask.getextrema()[1] < 100:
            raise ValueError('Fitted ink too weak or distorted. Review the mixed samples.')
        ratios.append(ratio)
    return dict(changed=len(ratios), min_mass=min(ratios), max_mass=max(ratios))


def _validate(samples, standard, unique):
    """Hold out entire keys, then measure exported contours using up to five folds."""
    import torch
    if len(unique) < 2:
        return None, None
    held = frozenset(random.Random(SEED).sample(unique, (len(unique)+4)//5))
    _, evaluation = _train(samples, held)
    keys, x, y = samples
    count = min(5, len(unique))
    folds, exported = [], {}
    for i in range(count):
        group = unique[i::count]
        model, detail = _train(samples, frozenset(group))
        output = _export(model, {k:standard[k] for k in group})
        projected = {k:_canonical(rows[0]) for k, rows in output.items()}
        exported = exported | projected
        selected = [j for j,k in enumerate(keys) if k in projected]
        pred = torch.stack([projected[keys[j]] for j in selected])
        folds.append(detail | dict(exported=float(_similarity(pred, y[selected]).mean())))
    baseline = _similarity(x, y)
    score = _similarity(torch.stack([exported[k] for k in keys]), y)
    return evaluation, dict(folds=folds, samples=len(keys), baseline=float(baseline.mean()),
                            exported=float(score.mean()), improved=int((score>baseline).sum()))


def _transfer(pairs, standard):
    import torch
    if not pairs:
        return {}, None
    keys = tuple(k for k,_ in pairs)
    unique = sorted(set(keys))
    inputs = {k:_canonical(standard[k][0]) for k in unique}
    samples = (keys, torch.stack([inputs[k] for k in keys]),
               torch.stack([_canonical(r) for _,r in pairs]))
    evaluation, cv = _validate(samples, standard, unique)
    net, final = _train(samples, frozenset())
    restored = _network()
    restored.load_state_dict(net.state_dict())
    out = _export(restored.eval(), standard)
    report = dict(seed=SEED, batch=BATCH, epochs=EPOCHS, device=str(next(net.parameters()).device),
                  threads=torch.get_num_threads(), parameters=sum(p.numel() for p in net.parameters()),
                  optimizer='AdamW', lr=LR, weight_decay=DECAY, evaluation=evaluation, cv=cv,
                  metric='aligned multiscale soft Dice', final=final, checks=_checks(out, standard))
    return out, report


def _fit(pairs, latin, standard, device):
    import torch
    cuda = bool(latin) and device == 'cuda'
    if cuda and not torch.cuda.is_available():
        raise ValueError('CUDA requested for English training but not available.')
    threads = torch.get_num_threads()
    try:
        torch.set_num_threads(2)
        with torch.random.fork_rng(devices=[torch.cuda.current_device()] if cuda else []):
            transferred, transfer = _transfer(pairs, standard)
            english, contour = fit_latin.fit(latin, device) if latin else ({}, None)
    finally:
        torch.set_num_threads(threads)
    return transferred, english, transfer, contour


def fit(inks, standard, device):
    """Return trained symbols, reconstructed words and aggregate training diagnostics."""
    if device not in ('cpu', 'cuda'):
        raise ValueError('Expected cpu or cuda.')
    pairs, latin, unusable = _inputs(inks, standard)
    transferred, decoded, transfer, english = (_fit(pairs, latin, standard, device)
                                                if pairs or latin else ({}, {}, None, None))
    letters = {k:v for k,v in decoded.items() if len(k)==1}
    words = {k:v for k,v in decoded.items() if len(k)>1}
    extra = transferred | letters
    letter_count = sum(map(len, letters.values()))
    word_count = sum(map(len, words.values()))
    count = letter_count + word_count
    report = dict(paired_keys=len({k for k,_ in pairs}), paired_samples=len(pairs),
                  digit_samples=sum(k in string.digits for k,_ in pairs),
                  letter_samples=letter_count, word_samples=word_count, generated=len(extra),
                  latin_keys=len(letters)+len(words), latin_samples=count, words=len(words),
                  unusable=unusable+len(latin)-count, transfer=transfer, english=english)
    return _verify(extra, inks), _verify(words, inks), report

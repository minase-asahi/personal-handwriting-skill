"""Learn compact contour codes for supplied English letters and whole words.

The shared decoder reconstructs known entries. It cannot invent missing words.
Torch is only imported when fitting, keeping the rendering environment lightweight.
"""
import base64
import io

from PIL import Image
import profiles
import typeset


def pack(mask, metrics):
    stream = io.BytesIO()
    mask.save(stream, 'PNG', optimize=True)
    return {'metrics': list(metrics), 'png': base64.b64encode(stream.getvalue()).decode('ascii')}


def _canvas(record):
    import numpy as np
    mark = typeset.decode(record)
    scale = min(218 / mark.width, 80 / mark.height)
    size = tuple(max(1, round(value*scale)) for value in (mark.width, mark.height))
    box = mark.mask.point(lambda t: 255 if t > 28 else 0).getbbox()
    tile = mark.mask.crop(box).resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new('L', (240, 96))
    canvas.paste(tile, ((240-size[0])//2, (96-size[1])//2))
    return np.asarray(canvas, dtype=np.float32) / max(1, tile.getextrema()[1])


def _fields(rows):
    """Truncated signed Chebyshev distance, plus a subpixel edge adjustment."""
    import numpy as np
    import torch
    import torch.nn.functional as F
    gray = torch.from_numpy(np.stack([_canvas(record) for _, record in rows]))[:, None]
    inside = (gray > .43).float()
    sign = 2*inside - 1
    distance = .5*sign + .4*(gray-inside)
    region = sign
    for _ in range(4):
        high = F.max_pool2d(region, 3, 1, 1)
        low = -F.max_pool2d(-region, 3, 1, 1)
        region = high.clamp(max=0) + low.clamp(min=0)
        distance = distance + region
    return F.avg_pool2d(distance/4, 3, 1, 1, count_include_pad=False).clamp(-1, 1)


def _decoder():
    from torch import nn
    return nn.Sequential(
        nn.Conv2d(6, 32, 3, padding=1), nn.PixelShuffle(2), nn.SiLU(),
        nn.Conv2d(8, 16, 3, padding=1), nn.PixelShuffle(2), nn.SiLU(),
        nn.Conv2d(4, 1, 3, padding=1, padding_mode='replicate'))


def _train(target):
    import torch
    from torch import nn
    decoder = _decoder().to(target.device)
    codes = nn.Parameter(torch.randn(len(target), 6, 24, 60, device=target.device)*.03)
    opt = torch.optim.AdamW([dict(params=[codes], lr=.065),
                             dict(params=decoder.parameters(), lr=.006)], weight_decay=.0001)
    epochs = 80
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs, eta_min=.0003)
    for _ in range(epochs):
        for ids in torch.randperm(len(target), device=target.device).split(16):
            opt.zero_grad(set_to_none=True)
            pred = decoder(codes[ids])
            field = target[ids]
            boundary = 1 + 5*(1-field.abs())
            fidelity = ((pred-field).square()*boundary).mean()
            curvature = sum(pred.diff(n=2, dim=i).square().mean() for i in (2, 3))
            (fidelity + .18*curvature).backward()
            nn.utils.clip_grad_norm_([codes, *decoder.parameters()], 1., error_if_nonfinite=True)
            opt.step()
        schedule.step()
    with torch.inference_mode():
        return torch.cat([decoder(block).cpu() for block in codes.split(16)])[:, 0]


def _decode(field, metrics):
    import numpy as np
    signed = field.numpy()
    if not np.isfinite(signed).all() or signed.max() <= 0:
        raise ValueError('English contour did not converge. Check the supplied crops.')
    yy, xx = np.nonzero(signed > -.015)
    box = signed[max(0, yy.min()-1):yy.max()+2, max(0, xx.min()-1):xx.max()+2]
    size = min(498, metrics[0]*3), min(198, metrics[1]*3)
    enlarged = Image.fromarray(box).resize(size, Image.Resampling.BICUBIC)
    alpha = np.clip((np.asarray(enlarged)+.015)*12+.5, 0, 1)
    tile = Image.fromarray(np.rint(255*alpha).astype(np.uint8))
    return pack(tile, metrics)


def fit(rows, device):
    """Bound working memory by fitting independent groups of up to 192 samples."""
    decoded = {}
    for start in range(0, len(rows), 192):
        block = rows[start:start+192]
        predictions = _train(_fields(block).to(device))
        for field, (key, record) in zip(predictions, block, strict=True):
            generated = _decode(field, record['metrics'])
            decoded[key] = [*decoded.get(key, []), generated]
    return profiles.checked(decoded)

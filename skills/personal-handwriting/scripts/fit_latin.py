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


SEED, EPOCHS, BATCH = 14781, 120, 18
LEARNING_RATES = (.043, .003)
DECAY, ETA_MIN, CURVATURE = .0001, .00018, .25
CODE_SHAPE = (12, 12, 30)


def _cv2():
    try:
        import cv2
    except ImportError as exc:
        raise ValueError('English contour training requires OpenCV in the training environment.') from exc
    return cv2


def distance_field(record):
    """Signed Euclidean field for a cropped, metric-scaled glyph on a 240 by 96 canvas."""
    import numpy as np
    cv2 = _cv2()
    mark = typeset.decode(record)
    alpha = np.asarray(mark.mask, dtype=np.float32) / 255
    y, x = np.nonzero(alpha > .33)
    if not len(x):
        return None
    scale = min(218 / mark.width, 80 / mark.height)
    w, h = (max(1, round(v*scale)) for v in (mark.width, mark.height))
    cropped = alpha[y.min():y.max()+1, x.min():x.max()+1]
    area = cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)
    left, top = (240-w)//2, (96-h)//2
    canvas = np.pad(area, ((top, 96-h-top), (left, 240-w-left)))
    ink = cv2.GaussianBlur(canvas, (0, 0), .78)
    inner = (ink > .415).astype('uint8')
    if not inner.any():
        return None
    def dist(mask):
        return cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    sdf = dist(inner)-dist(1-inner)
    subpixel = sdf-.5*np.sign(sdf)+.38*(ink-inner)
    return np.clip(cv2.GaussianBlur(subpixel, (0, 0), .78)/4, -1., 1.)


def network(count):
    import torch
    from torch import nn
    class Latin(nn.Module):
        def __init__(self):
            super().__init__()
            self.code = nn.Parameter(torch.randn(count, *CODE_SHAPE)*.08)
            self.decode = nn.Sequential(
                nn.Conv2d(12, 40, 3, padding=1), nn.SiLU(),
                nn.Conv2d(40, 96, 3, padding=1), nn.PixelShuffle(2), nn.SiLU(),
                nn.Conv2d(24, 64, 3, padding=1), nn.PixelShuffle(2), nn.SiLU(),
                nn.Conv2d(16, 32, 3, padding=1), nn.PixelShuffle(2), nn.SiLU(),
                nn.Conv2d(8, 1, 5, padding=2, padding_mode='replicate'))

        def forward(self, index):
            return self.decode(self.code[index])
    return Latin()


def loss(pred, field):
    weight = 1. + 5.*(1.-field.abs())
    fidelity = ((pred-field).square()*weight).mean()
    smooth = sum(pred.diff(n=2, dim=i).square().mean() for i in (2, 3))
    return fidelity + CURVATURE*smooth


def _train(net, target):
    import torch
    opt = torch.optim.AdamW([{'params':[net.code], 'lr':LEARNING_RATES[0]},
                             {'params':net.decode.parameters(), 'lr':LEARNING_RATES[1]}],
                            weight_decay=DECAY)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, EPOCHS, eta_min=ETA_MIN)
    history = []
    for _ in range(EPOCHS):
        total = 0
        for ids in torch.randperm(len(target), device=target.device).split(BATCH):
            opt.zero_grad(set_to_none=True)
            value = loss(net(ids), target[ids])
            value.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1., error_if_nonfinite=True)
            opt.step()
            total = total + value.detach()*len(ids)
        schedule.step()
        history.append(float(total/len(target)))
    return history


def _decode(field, metrics):
    import numpy as np
    cv2 = _cv2()
    gray = field.detach().float().cpu().numpy()
    if not np.isfinite(gray).all() or gray.max() <= 0:
        raise ValueError('English contour did not converge. Check the supplied crops.')
    dims = min(498, metrics[0]*3), min(198, metrics[1]*3)
    ink = cv2.GaussianBlur(gray, (0, 0), .63)
    y, x = np.nonzero(ink > -.018)
    if not len(x):
        raise ValueError('Empty English contour.')
    box = ink[max(0,y.min()-1):y.max()+2, max(0,x.min()-1):x.max()+2]
    smooth = cv2.resize(box, dims, interpolation=cv2.INTER_CUBIC)
    alpha = np.clip((smooth+.015)*12+.5, 0, 1)
    return pack(Image.fromarray(np.rint(255*alpha).astype(np.uint8)), metrics)


def _export(model, labels):
    import torch
    decoded = {}
    with torch.inference_mode():
        for offset in range(0, len(labels), BATCH):
            end = min(len(labels), offset+BATCH)
            result = model(torch.arange(offset, end, device=model.code.device)).cpu()
            for field, (key, dims) in zip(result[:, 0], labels[offset:end], strict=True):
                decoded[key] = [*decoded.get(key, []), _decode(field, dims)]
    return profiles.checked(decoded)


def fit(rows, device):
    """Jointly fit all usable records. Caller isolates the CPU and selected CUDA RNG."""
    import numpy as np
    import torch
    prepared = [(key, entry['metrics'], field) for key, entry in rows
                if (field := distance_field(entry)) is not None]
    if not prepared:
        return {}, None
    labels = [(key, metrics) for key, metrics, _ in prepared]
    target = torch.from_numpy(np.stack([v for _, _, v in prepared])[:, None])
    torch.random.default_generator.manual_seed(SEED)
    if device == 'cuda':
        torch.cuda.manual_seed(SEED)
    net = network(len(labels)).to(device)
    history = _train(net, target.to(device))
    # The reviewed reconstruction uses a freshly initialized CPU decoder with the fitted weights.
    restored = network(len(labels))
    restored.load_state_dict({k:v.detach().cpu() for k,v in net.state_dict().items()})
    decoded = _export(restored.eval(), labels)
    report = dict(device=str(net.code.device), export_device='cpu', samples=len(labels),
                  seed=SEED, batch=BATCH, epochs=len(history), steps=len(history)*((len(labels)+BATCH-1)//BATCH),
                  code_shape=list(CODE_SHAPE), parameters=sum(p.numel() for p in net.parameters()),
                  optimizer='AdamW', lr=list(LEARNING_RATES), weight_decay=DECAY, eta_min=ETA_MIN,
                  schedule='CosineAnnealingLR', curvature=CURVATURE, opencv=_cv2().__version__,
                  loss_start=history[0], loss_end=history[-1])
    return decoded, report

"""Geometry and pen-width adapter with a differentiable, antialiased stroke renderer."""
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

EM = 512
DEFAULT_RADIUS = 12.5 / EM
MAX_POINTS = 240
MAX_DISTANCE_PAIRS = 6_000_000


def _stroke_features(line):
    raw = np.asarray(line, np.float32)
    if raw.ndim != 1 or not raw.size or raw.size % 2 or not np.all((raw >= 0) & (raw <= EM)):
        raise ValueError("Bad vector coordinates")
    pts = raw.reshape(-1, 2) / EM
    delta = np.diff(pts, axis=0)
    length = np.linalg.norm(delta, axis=1)
    direction = delta / (length[:, None] + 1e-6)
    zero = np.zeros((1, 2), np.float32)
    t = np.r_[0., length.cumsum()] / (length.sum() + 1e-6)
    idx = np.arange(len(pts))
    local = np.column_stack((
        np.vstack((zero, direction)), np.vstack((direction, zero)),
        np.r_[0., length] * 5, np.r_[length, 0.] * 5,
        idx == 0, idx == len(pts) - 1, t * 2 - 1, np.full(len(pts), length.sum())
    ))
    # A final point references itself, never the following stroke's first point.
    return pts, local, np.minimum(idx + 1, len(pts) - 1)


def features(record):
    if not record or sum(map(len, record)) > 2 * MAX_POINTS:
        raise ValueError("Missing or excessive path")
    parts = [_stroke_features(line) for line in record]
    pts = np.concatenate([part[0] for part in parts])
    local = np.concatenate([part[1] for part in parts])
    offsets = np.cumsum([0] + [len(part[0]) for part in parts[:-1]])
    following = np.concatenate([part[2] + offset for part, offset in zip(parts, offsets)])
    xy = 2 * pts - 1
    context = np.r_[np.ptp(pts, 0), xy.mean(0), xy.std(0), len(parts)/10, local[:, 5].sum()/25]
    x = np.column_stack((xy, xy**2, xy[:, 0] * xy[:, 1], local, np.tile(context, (len(pts), 1))))
    return pts, following.astype(np.int64), x.astype("float32")


def pack(paths, device):
    rows = list(map(features, paths))
    n = max(len(row[0]) for row in rows)

    def pad(array):
        return np.pad(array, [(0, n - len(array))] + [(0, 0)] * (array.ndim - 1))

    groups = [np.stack(list(map(pad, group))) for group in zip(*rows)]
    mask = np.stack([np.arange(n) < len(row[0]) for row in rows])
    return tuple(torch.as_tensor(array, device=device) for array in groups + [mask])


def take(batch, ids):
    return tuple(field[ids] for field in batch)


class Pen(nn.Module):
    """Shared point model. No character IDs, target pixels or per-glyph parameters."""

    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(nn.Linear(23, 48), nn.SiLU(), nn.Linear(48, 48), nn.SiLU())
        self.head = nn.Sequential(nn.Linear(96, 32), nn.SiLU(), nn.Linear(32, 3))
        nn.init.zeros_(self.head[-1].weight)
        nn.init.zeros_(self.head[-1].bias)
        self.affine = nn.Parameter(torch.zeros(2, 2))

    def forward(self, batch):
        pts, _, x, valid = batch
        h = self.encoder(x)
        mask = valid.unsqueeze(-1).float()
        context = (h * mask).sum(1, True) / mask.sum(1, True)
        delta = self.head(torch.cat((h, context.expand_as(h)), dim=-1))
        drift = (pts - .5) @ self.affine
        moved = pts + .093 * torch.tanh(delta[:, :, :2] + drift * 8)
        radius = DEFAULT_RADIUS * (1 + .52 * torch.tanh(delta[:, :, 2]))
        return moved, radius


def _lookup(data, idx):
    return data.gather(1, idx.unsqueeze(-1).expand(-1, -1, data.size(-1)))


def _distance(pixel, a, b):
    vector = b - a
    proj = ((pixel - a) * vector).sum(-1) / (vector.square().sum(-1) + 1e-9)
    t = proj.clamp(0, 1)
    dist = ((pixel - a) - vector * t[..., None]).square().sum(-1)
    return (dist + 1e-10).sqrt(), t


@torch.no_grad()
def _closest(xy, a, b, r1, r2, mask):
    # Only the closest capsule needs gradients. Avoid storing all distances for backward.
    x, y = xy.unbind(-1)
    ax, ay = a.unbind(-1)
    vx, vy = (b - a).unbind(-1)
    dx = x[None, :, None] - ax[:, None, :]
    dy = y[None, :, None] - ay[:, None, :]
    magnitude = (vx.square() + vy.square() + 1e-9)[:, None]
    t = ((dx * vx[:, None] + dy * vy[:, None]) / magnitude).clamp(0, 1)
    sq = (dx - t * vx[:, None]).square() + (dy - t * vy[:, None]).square()
    sdf = sq.sqrt() - r1[:, None] - t * (r2 - r1)[:, None]
    return sdf.masked_fill(~mask[:, None], 2.).argmin(2)


def ink(pts, radius, following, size, valid):
    ends = _lookup(pts, following)
    widths = radius.gather(1, following)
    axes = (torch.arange(size, device=pts.device, dtype=pts.dtype) + .5) / size
    grid = torch.stack(torch.meshgrid(axes, axes, indexing="xy"), dim=2).reshape(-1, 2)

    def coverage(pixels):
        idx = _closest(pixels, pts, ends, radius, widths, valid)
        distance, t = _distance(pixels, _lookup(pts, idx), _lookup(ends, idx))
        r = radius.gather(1, idx) * (1 - t) + widths.gather(1, idx) * t
        return torch.sigmoid((r - distance) * (size * 3.7))

    block = max(256, MAX_DISTANCE_PAIRS // (pts.size(0) * pts.size(1)))
    pieces = [coverage(pixels) for pixels in grid.split(block)]
    return torch.cat(pieces, dim=1).reshape(len(pts), 1, size, size)


def compare(pred, target):
    """Soft Dice overlap at three neighbourhood scales. Not a handwriting ID score."""
    dims = (1, 2, 3)

    def dice(a, b):
        return 2 * (a*b).sum(dims) / (a.square().sum(dims) + b.square().sum(dims) + 1e-7)

    def smooth(a, k):
        return F.avg_pool2d(a, k, 1, k//2, count_include_pad=False)

    return torch.stack([dice(pred, target), dice(smooth(pred, 5), smooth(target, 5)),
                        dice(smooth(pred, 11), smooth(target, 11))], 1)


def objective(model, batch, target):
    pts, follow, _, valid = batch
    moved, radius = model(batch)
    pred = ink(moved, radius, follow, target.size(-1), valid)
    errors = 1 - compare(pred, target)
    area = (pred.mean((1, 2, 3)) - target.mean((1, 2, 3))).abs()
    delta = moved - pts
    bend = (_lookup(delta, follow) - delta).square().sum(-1)
    penalty = 5*delta.square().sum(-1) + 22*bend + .03*(radius/DEFAULT_RADIUS - 1).square()
    data = errors[:, 0]*.13 + errors[:, 1]*.45 + errors[:, 2]*.42 + .35*area
    return data.mean() + (penalty * valid).sum()/valid.sum()

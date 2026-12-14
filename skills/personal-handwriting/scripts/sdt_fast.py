"""Incremental evaluation of the bundled SDT's causal, pre-norm decoder.

Keep the reference implementation intact for parity checks. A single writer is
shared by the whole batch. Only the masked prefix can affect the next pen point.
"""
import torch
from torch.nn import functional as F
from runtime import MAX_REFERENCES


def _heads(x, heads):
    # Batch, sequence, channels -> batch, heads, sequence, head depth.
    return x.unflatten(-1, (heads, -1)).transpose(1, 2)


def _attention(attn, q, k, v):
    q = _heads(q.unsqueeze(1), attn.num_heads)
    h = F.scaled_dot_product_attention(q, k, v)
    return attn.out_proj(h.flatten(1))


def _memory(layer, style):
    attn = layer.multihead_attn
    d = attn.embed_dim
    kv = F.linear(style.transpose(0, 1), attn.in_proj_weight[d:], attn.in_proj_bias[d:])
    return tuple(_heads(t, attn.num_heads).contiguous() for t in kv.chunk(2, dim=-1))


def _step(x, layer, memory, cache, i):
    attn = layer.self_attn
    q, k, v = F.linear(layer.norm1(x), attn.in_proj_weight, attn.in_proj_bias).chunk(3, dim=-1)
    keys, values = cache
    keys[:, :, i] = k.unflatten(-1, (attn.num_heads, -1))
    values[:, :, i] = v.unflatten(-1, (attn.num_heads, -1))
    x = x + _attention(attn, q, keys[:, :, :i+1], values[:, :, :i+1])
    cross = layer.multihead_attn
    q = F.linear(layer.norm2(x), cross.in_proj_weight[:cross.embed_dim], cross.in_proj_bias[:cross.embed_dim])
    x = x + _attention(cross, q, *memory)
    return x + layer.linear2(layer.activation(layer.linear1(layer.norm3(x))))


def _pen(pred):
    # Same maximum-probability component and pen state as sdt_core.gmm.
    index = pred[:, 3:23].softmax(-1).argmax(-1, keepdim=True)
    xy = pred[:, 23:63].reshape(-1, 2, 20).gather(2, index[:, None].expand(-1, 2, 1))
    state = pred.new_zeros((len(pred), 3))
    state.scatter_(1, pred[:, :3].argmax(-1, keepdim=True), 1)
    return torch.cat((xy.squeeze(-1), state), dim=1)


def _encode(model, style):
    # Each tile is independent in eval mode. Restore (spatial token, reference)
    # order so chunking only limits peak encoder memory, never the evidence.
    chunks = [model.encode_style(group) for group in style.split(32, dim=1)]
    sizes = [group.size(1) for group in style.split(32, dim=1)]
    return tuple(torch.cat([part.unflatten(0, (-1, n)) for part, n in zip(parts, sizes, strict=True)],
                           dim=1).flatten(0,1) for parts in zip(*chunks, strict=True))


@torch.inference_mode()
def decoder(model, style):
    if (model.training or style.ndim != 5 or len(style) != 1 or not 1 <= style.size(1) <= MAX_REFERENCES
            or style.shape[2:] != (1,64,64)):
        raise ValueError("请使用评估模式和单一书写者的 1 至 300 张参考字图。")
    layers = []
    for block, features in zip((model.wri_decoder, model.gly_decoder),
                               _encode(model, style), strict=True):
        layers.append((block.norm, [(layer, _memory(layer, features)) for layer in block.layers]))

    @torch.inference_mode()
    def predict(tiles, limit):
        x = model.content_encoder(tiles).mean(0)
        n = x.size(0)
        cache = [[x.new_empty(2, n, layer.self_attn.num_heads, limit, layer.self_attn.head_dim)
                  for layer, _ in group] for _, group in layers]
        output = x.new_zeros(n, limit, 5)
        done = torch.zeros(n, device=x.device, dtype=torch.bool)
        for i in range(limit):
            x = model.add_position(x, step=i)
            for (norm, group), slots in zip(layers, cache, strict=True):
                for (layer, memory), slot in zip(group, slots, strict=True):
                    x = _step(x, layer, memory, slot, i)
                x = norm(x)
            point = _pen(model.EmbtoSeq(x))
            output[:, i] = point.masked_fill(done[:, None], 0)
            done |= point[:, 4].bool()
            if (i+1) % 8 == 0 and done.all():
                break
            x = model.SeqtoEmb(point)
        return output

    return predict

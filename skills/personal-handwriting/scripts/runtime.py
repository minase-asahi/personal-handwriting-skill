"""Offline, dependency-free checks for the optional model environment."""
import hashlib
import re

MAX_REFERENCES = 300


def usable_han(char):
    return len(char) == 1 and '一' <= char <= '鿿' and bool(char.encode('gb2312', errors='ignore'))


def sample_label(path):
    """Resolve a labeled crop, never count arbitrary filenames as different Hanzi."""
    stem = path.stem
    if usable_han(stem):
        return stem
    match = re.fullmatch(r'(?:[0-9]{3}-|U\+?)?([0-9A-F]{4,6})(?:_[0-9]+)?', stem, re.I)
    if not match or int(match[1],16) > 0x10ffff:
        return None
    char = chr(int(match[1],16))
    return char if usable_han(char) else None


def reference_warnings(count):
    if not count:
        return ['没有可用的 GB2312 汉字参考图，已跳过模型扩字。']
    if count < 15:
        return [f'只有 {count} 个可用汉字，笔迹风格可能不稳定。可补充不同结构的清晰汉字。']
    return []

CHECKPOINT_SHA = "e23ae03af8099c9fa09bc4f1b80dad3f3457cc73e651e4f6e23ff6aa1e41aa89"
TILES_SHA = "732ea25af939d424ef147a7597c59ade8001158ee13c6a145fe4fdd2241c5fdc"
CONTENT_SHA = "374779cb759382e3c440c7d689ad280799c72b5d3ca9c63a7cb9b8efaa865047"


def verified_bytes(path, expected, limit):
    """Verify the exact bytes used subsequently, before decoding any model data."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError(f"模型资源缺少或格式有误，请检查 {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"模型文件校验失败，请核对来源和版本 {path.name}")
    return data


CHECKPOINT = 'checkpoint-iter199999.pth'
LIMITS = {CHECKPOINT: (CHECKPOINT_SHA, 275_000_000),
          'templates.npz': (TILES_SHA, 2_000_000),
          'Chinese_content.pkl': (CONTENT_SHA, 30_000_000)}


def diagnose(runtime, samples, packages):
    issues = []
    report = {'issues':issues}
    missing = [name for name in ('PIL','numpy','torch','torchvision','einops')
               if not packages.get(name)]
    if missing:
        issues.append('扩字环境缺少 ' + '、'.join(missing) + '。')
    if samples:
        count = sum(p.suffix.lower() == '.png' and not p.is_symlink() and p.is_file()
                    for p in samples.iterdir()) if samples.is_dir() else 0
        report['samples'] = count
        verified = None if count else 0
        if count and packages.get('PIL') and packages.get('numpy'):
            from generate_sdt import usable_samples
            verified = len(usable_samples(samples))
        report.update(references=verified, reference_limit=MAX_REFERENCES,
                      warnings=reference_warnings(verified) if verified is not None else [])
        if verified == 0:
            issues.append('需要至少一张可用的汉字单字 PNG，请用汉字或 Unicode 码位命名。')
    if runtime:
        folder = runtime / 'model'
        template = 'templates.npz' if (folder/'templates.npz').exists() else 'Chinese_content.pkl'
        for label, name in [('checkpoint', CHECKPOINT), ('template', template)]:
            path = folder / name
            report[label + '_present'] = path.is_file()
            try:
                verified_bytes(path, *LIMITS[name])
            except (OSError, ValueError):
                names = name if label == 'checkpoint' else 'templates.npz 或 Chinese_content.pkl'
                issues.append(f'请补齐或校验 model/{names}。')
                report[label + '_verified'] = False
            else:
                report[label + '_verified'] = True
    if issues:
        report['next'] = '按 references/sdt.md 准备资源，或直接使用补写表。'
    return report


def prepare(runtime, checkpoint, template):
    """Stage only known local model assets, without downloading or loading weights."""
    dest = runtime / 'model'
    if dest.is_symlink() or runtime.is_symlink():
        raise ValueError('请使用普通模型目录。')
    target = 'templates.npz' if template.suffix.lower() == '.npz' else 'Chinese_content.pkl'
    files = [(checkpoint, CHECKPOINT), (template, target)]
    # Validate both inputs and any existing destinations before creating anything.
    for source, name in files:
        verified_bytes(source, *LIMITS[name])
        if (dest/name).exists() or (dest/name).is_symlink():
            verified_bytes(dest/name, *LIMITS[name])
    if target != 'templates.npz' and (dest/'templates.npz').exists():
        verified_bytes(dest/'templates.npz', *LIMITS['templates.npz'])
    dest.mkdir(parents=True, exist_ok=True)
    for source, name in files:
        path = dest / name
        if not path.exists():
            data = verified_bytes(source, *LIMITS[name])
            with path.open('xb') as stream:
                stream.write(data)
            del data
        verified_bytes(path, *LIMITS[name])
    return {'verified':[str(dest/name) for _, name in files]}

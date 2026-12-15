"""Organize only the user's designated top-level photos. No model dependencies."""
import hashlib
import os
import shutil
import stat

PHOTOS = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.tif', '.tiff', '.bmp'}
ARCHIVE = '原始样本'


def ordinary(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT or not directory and info.st_nlink != 1):
        raise ValueError('项目中只允许普通目录和文件，不可使用链接。')
    return path


def ensure_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    return ordinary(path, True)


def digest(path, limit=None):
    ordinary(path)
    if limit is not None and path.stat().st_size > limit:
        raise ValueError('文件过大，请检查输入。')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _listed(folder):
    return [ordinary(p) for p in sorted(ordinary(folder, True).iterdir())
            if p.suffix.lower() in PHOTOS and not p.is_dir()]


def _copy_new(source, target):
    """Exclusive creation also protects against a conflicting file appearing mid-copy."""
    with ordinary(source).open('rb') as reader, target.open('xb') as writer:
        original = os.fstat(reader.fileno())
        created = os.fstat(writer.fileno())
        try:
            shutil.copyfileobj(reader, writer, length=1 << 20)
            writer.flush()
            os.fsync(writer.fileno())
        except OSError:
            writer.close()
            if os.path.samestat(created, target.lstat()):
                target.unlink()
            raise
    # A skipped page from an older project is keyed by source size and mtime.
    os.utime(ordinary(target), ns=(original.st_atime_ns, original.st_mtime_ns))


def _verify(source, target):
    if digest(source) != digest(target):
        raise ValueError(f'项目顶层与原始样本中的「{source.name}」内容不同，请先为其中一张改名。')


def inventory(root, *, initialize, legacy):
    """A managed project reads its archive; prepare() never creates or moves files."""
    folder = root / ARCHIVE
    top = _listed(root)
    present = os.path.lexists(folder)
    if not present and legacy and not initialize:
        return {p.name: p for p in top}, []
    if not present and initialize and top:
        ensure_dir(folder)
        present = True
    if present and os.path.lexists(ordinary(folder, True) / '.git'):
        raise ValueError('「原始样本」不能是 Git 仓库。')
    targets = {p: p for p in _listed(folder)} if present else {}
    imports = []
    for source in top:
        target = folder / source.name
        if target not in targets:
            if not initialize:
                raise ValueError('项目顶层有尚未归档的照片，请先运行 workspace。')
            _copy_new(source, target)
            targets[target] = target
        _verify(source, targets[target])
        imports.append((source, targets[target]))
    if not targets:
        raise ValueError('请将笔迹照片放在项目顶层或「原始样本」内。')
    return {p.name: p for p in sorted(targets.values())}, imports


def finish_move(imports):
    """Move only after every copy and the project index have been saved successfully."""
    for source, target in imports:
        ordinary(source.parent, True)
        ordinary(target.parent, True)
        _verify(source, target)
        source.unlink()

"""Private, versioned first-run projects. The bootstrap preflight uses only stdlib."""
from argparse import Namespace
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

PHOTOS = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.tif', '.tiff', '.bmp'}
REASONS = ('unclear', 'unrelated', 'duplicate', 'unsupported', 'private')
INVALID = '项目记录损坏或不匹配，请检查 local/handwriting，不要覆盖原件。'


def _ordinary(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT or not directory and info.st_nlink != 1):
        raise ValueError('项目中只允许普通目录和文件，不可使用链接。')
    return path


def _directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    return _ordinary(path, True)


def _hash(path, limit=32 << 20):
    if _ordinary(path).stat().st_size > limit:
        raise ValueError('文件过大，请检查输入。')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _snapshot(folder):
    _ordinary(folder, True)
    samples = _ordinary(folder / 'samples', True)
    files = [folder / 'review.png', folder / 'ink.json', *sorted(samples.glob('*.png'))]
    payload = [(p.name, _hash(p)) for p in files]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _read(file):
    if _ordinary(file).stat().st_size > 4 << 20:
        raise ValueError(INVALID)
    doc = json.loads(file.read_bytes())
    if not isinstance(doc, dict) or doc.get('version') != 1 or not isinstance(doc.get('pages'), list):
        raise ValueError(INVALID)
    pages = doc['pages']
    for page in pages:
        if (not isinstance(page, dict) or not isinstance(page.get('name'), str)
                or type(page.get('revision')) is not int or page['revision'] < 0
                or any(type(page[k]) is not int or page[k] < 0
                       for k in ('captured','kept_variants','dropped_variants') if k in page)
                or page.get('status') not in ('pending', 'review', 'approved', 'skipped')
                or page['status'] == 'skipped' and page.get('reason') not in REASONS):
            raise ValueError(INVALID)
    if len({p['name'] for p in pages}) != len(pages):
        raise ValueError(INVALID)
    return pages


def _save(file, pages):
    data = json.dumps({'version': 1, 'pages': pages}, ensure_ascii=True, indent=2).encode()
    if len(data) > 4 << 20:
        raise ValueError('照片过多，请拆分项目。')
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)


def _refresh(page, photo, spec):
    if page['status'] == 'pending':
        return page
    if page['status'] == 'skipped':
        info = photo.stat()
        if page.get('stamp') == [info.st_size, info.st_mtime_ns]:
            return page
    elif (spec.exists() and page.get('spec_hash') == _hash(spec, 128 << 10)
          and page.get('source') == _hash(photo)):
        return page
    return dict(name=photo.name, revision=page['revision'], status='pending')


def _inventory(root, *, initialize):
    _ordinary(root, True)
    root = root.resolve()
    code = Path(__file__).resolve().parents[1]
    repo = code.parent.parent if code.parent.name == 'skills' else code
    if (root / '.git').exists() or root.is_relative_to(repo):
        raise ValueError('请在公开代码仓库外选择私人项目目录。')
    photos = {p.name: _ordinary(p) for p in sorted(root.iterdir())
              if p.suffix.lower() in PHOTOS and not p.is_dir()}
    if not photos:
        raise ValueError('项目顶层未发现笔迹照片。')
    parent = _directory(root / 'local') if initialize else _ordinary(root / 'local', True)
    local = parent / 'handwriting'
    file = local / 'project.json'
    if not local.exists() and initialize:
        local.mkdir(mode=0o700)
        _save(file, [])
    _ordinary(local, True)
    previous = _read(file)
    names = {page['name'] for page in previous}
    if names - photos.keys():
        raise ValueError('已登记的照片缺失，请恢复原文件或在新项目重新登记。')
    for child in ('specs', 'captures', 'runs', 'runtime'):
        if initialize:
            _directory(local / child)
        else:
            _ordinary(local / child, True)
    pages = [_refresh(p, photos[p['name']], _spec(local, i)) for i, p in enumerate(previous, 1)]
    pages.extend(dict(name=n, revision=0, status='pending') for n in photos if n not in names)
    if initialize and pages != previous:
        _save(file, pages)
    return local, pages


def _folder(local, number, page):
    parent = _ordinary(local / 'captures' / f'{number:03}', True)
    return _ordinary(parent / f"v{page['revision']:03}", True)


def _verified(local, number, page):
    folder = _folder(local, number, page)
    if page.get('digest') != _snapshot(folder):
        raise ValueError(f'第 {number} 页的切字文件已变，请重新采集并核对。')
    return folder


def _spec(local, number):
    return local / 'specs' / f'{number:03}.json'


def _capture(local, number, page, photo):
    from capture import capture
    source = _hash(photo)
    spec = _spec(local, number)
    spec_hash = _hash(spec, 128 << 10)
    parent = _directory(local / 'captures' / f'{number:03}')
    revision = page['revision'] + 1
    while (parent / f'v{revision:03}').exists():
        revision += 1
    folder = parent / f'v{revision:03}'
    info = capture(photo, spec, folder)
    if _hash(photo) != source or _hash(spec, 128 << 10) != spec_hash:
        raise ValueError('照片或标注在采集期间发生了变化，请重新采集。')
    return dict(name=page['name'], revision=revision, status='review', source=source,
                spec_hash=spec_hash, digest=_snapshot(folder), captured=info['captured'],
                kept_variants=info['kept_variants'], dropped_variants=info['dropped_variants'])


def _change(args, local, number, page):
    photo = local.parent.parent / page['name']
    if args.capture is not None:
        return _capture(local, number, page, photo)
    if args.skip is not None:
        info = photo.stat()
        return dict(name=page['name'], revision=page['revision'], status='skipped',
                    reason=args.reason, stamp=[info.st_size, info.st_mtime_ns])
    if page['status'] != 'review':
        raise ValueError('请先采集此页并对照原图检查 review.png。')
    _verified(local, number, page)
    return dict(page, status='approved')


def _describe(local, number, page):
    info = dict(id=number, name=page['name'], status=page['status'], spec=str(_spec(local, number)))
    if page['status'] == 'skipped':
        return dict(info, reason=page['reason'])
    if page['status'] in ('review', 'approved'):
        return dict(info, review=str(_folder(local, number, page) / 'review.png'),
                    captured=page.get('captured'), kept_variants=page.get('kept_variants'),
                    dropped_variants=page.get('dropped_variants'))
    return info


def workspace(args):
    if (args.skip is None) != (args.reason is None):
        raise ValueError('仅跳过照片时需要 --reason。')
    local, pages = _inventory(args.root, initialize=True)
    number = next((v for v in (args.capture, args.approve, args.skip) if v is not None), None)
    if number is not None:
        if not 1 <= number <= len(pages):
            raise ValueError('请使用清单中的照片编号。')
        page = _change(args, local, number, pages[number - 1])
        pages = [*pages[:number - 1], page, *pages[number:]]
        _save(local / 'project.json', pages)
    states = {p['status'] for p in pages}
    return {'workspace': str(local), 'ready': 'approved' in states and states <= {'approved', 'skipped'},
            'pages': [_describe(local, i, p) for i, p in enumerate(pages, 1)]}


def prepare(args):
    """Check the entire project before bootstrap can install CUDA or download weights."""
    if not getattr(args, 'project', None):
        if not args.capture or not args.out:
            raise ValueError('请指定 --project 或同时提供 --capture 和 --out。')
        return args
    if args.capture or args.out or args.runtime:
        raise ValueError('项目模式自动分配采集、输出和缓存目录，不能另外指定路径。')
    local, pages = _inventory(args.project, initialize=False)
    pending = [i for i, p in enumerate(pages, 1) if p['status'] not in ('approved', 'skipped')]
    if pending:
        raise ValueError(f'还有照片未核对，请运行 workspace 检查编号 {pending[:20]}。')
    captures = [_verified(local, i, p) for i, p in enumerate(pages, 1) if p['status'] == 'approved']
    if not captures:
        raise ValueError('至少需要一页经核对的亲笔样本。')
    runs = local / 'runs'
    index = 1
    while (runs / f'{index:03}').exists():
        index += 1
    return Namespace(**(vars(args) | dict(capture=captures, out=runs / f'{index:03}',
                                         runtime=local / 'runtime', pages=pages)))


def report_pages(args, selection):
    """Count reviewed files by page without persisting photo names."""
    groups = (selection.refs, selection.validation, selection.test) if args.mode == 'model' else (
        selection.refs, {}, {})
    counts = [Counter(p.parent.parent for p in group.values()) for group in groups]
    manual = [dict(status='approved') for _ in selection.inks]
    folders = iter(ink.parent for ink in selection.inks)
    pages = []
    for i, page in enumerate(getattr(args, 'pages', manual), 1):
        folder = next(folders) if page['status'] == 'approved' else None
        refs, val, test = (group[folder] for group in counts)
        fields = ('status','revision','captured','kept_variants','dropped_variants')
        pages.append(dict({k:page.get(k) for k in fields}, id=i, references=refs, validation=val,
                          test=test, reason=page.get('reason') if folder is None else None))
    return pages

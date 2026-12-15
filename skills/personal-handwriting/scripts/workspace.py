"""Private, versioned first-run projects. The bootstrap preflight uses only stdlib."""
from argparse import Namespace
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import sample_archive
from sample_archive import ensure_dir as _directory, ordinary as _ordinary

REASONS = ('unclear', 'unrelated', 'duplicate', 'unsupported', 'private')
INVALID = '项目记录损坏或不匹配，请检查项目中的 project.json，不要覆盖原件。'


def _hash(path, limit=32 << 20):
    return sample_archive.digest(path, limit)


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


def _inside_checkout(root):
    if os.path.lexists(root / '.git'):
        return True
    for parent in root.parents:
        marker = parent / '.git'
        if not os.path.lexists(marker):
            continue
        # Git worktrees use a file. Ignore empty sandbox placeholder directories
        # on ancestors, but never follow a redirected repository marker.
        meta = marker.lstat()
        if (not stat.S_ISDIR(meta.st_mode)
                or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or os.path.lexists(marker / 'HEAD')):
            return True
    return False


def require_private(folder):
    """Apply the checkout boundary again when writing after initial setup."""
    if _inside_checkout(_ordinary(folder, True).resolve()):
        raise ValueError('私人项目及其受管目录不能位于 Git 仓库中。')


def require_managed_dirs(root):
    """Check only destinations, without traversing unrelated user folders."""
    require_private(root)
    for name in ('.runtime', '个人字库', '历史版本', '手写输出'):
        folder = root / name
        if os.path.lexists(folder) and os.path.lexists(_ordinary(folder, True) / '.git'):
            raise ValueError(f'「{name}」不能是 Git 仓库。')


def _locations(root):
    _ordinary(root, True)
    root = root.resolve()
    code = Path(__file__).resolve().parents[1]
    repo = code.parent.parent if code.parent.name == 'skills' else code
    if root.is_relative_to(repo):
        raise ValueError('请在公开代码仓库外选择私人项目目录。')
    private = root / '.runtime'
    old_parent = root / 'local'
    old = old_parent / 'handwriting'
    if os.path.lexists(old_parent):
        _ordinary(old_parent, True)
        if os.path.lexists(old):
            _ordinary(old, True)
            if os.path.lexists(private):
                _ordinary(private, True)
                if os.path.lexists(private / 'project.json'):
                    raise ValueError('发现两份项目记录，请先确认使用哪个项目。')
            require_private(root)
            require_private(old)
            return root, old, True
    require_managed_dirs(root)
    return root, private, False


def _inventory(root, *, initialize, move=False):
    root, local, legacy = _locations(root)
    children = ('specs', 'captures', 'runs', 'runtime' if legacy else 'model')
    for child in children:
        if os.path.lexists(local / child):
            require_private(local / child)
    file = local / 'project.json'
    exists = os.path.lexists(local)
    if exists or not initialize:
        _ordinary(local, True)
        previous = _read(file)
    else:
        previous = []
    photos, imports = sample_archive.inventory(root, initialize=initialize, legacy=legacy)
    if not exists and initialize:
        local.mkdir(mode=0o700)
        _save(file, [])
    names = {page['name'] for page in previous}
    if names - photos.keys():
        raise ValueError('已登记的照片缺失，请恢复原文件或在新项目重新登记。')
    for child in children:
        if initialize:
            _directory(local / child)
        else:
            _ordinary(local / child, True)
    pages = [_refresh(p, photos[p['name']], _spec(local, i)) for i, p in enumerate(previous, 1)]
    pages.extend(dict(name=n, revision=0, status='pending') for n in photos if n not in names)
    if initialize and pages != previous:
        _save(file, pages)
    if move:
        sample_archive.finish_move(imports)
    return local, pages, photos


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
    require_private(parent)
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


def _change(args, local, number, page, photo):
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


def _describe(local, number, page, photo):
    info = dict(id=number, name=page['name'], photo=str(photo),
                status=page['status'], spec=str(_spec(local, number)))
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
    number = next((v for v in (args.capture, args.approve, args.skip) if v is not None), None)
    move = getattr(args, 'move_originals', False)
    if move and number is not None:
        raise ValueError('请先单独执行 --move-originals 归档照片，再采集或核对。')
    local, pages, photos = _inventory(args.root, initialize=True, move=move)
    if number is not None:
        if not 1 <= number <= len(pages):
            raise ValueError('请使用清单中的照片编号。')
        current = pages[number - 1]
        page = _change(args, local, number, current, photos[current['name']])
        pages = [*pages[:number - 1], page, *pages[number:]]
        _save(local / 'project.json', pages)
    states = {p['status'] for p in pages}
    return {'workspace': str(local), 'ready': 'approved' in states and states <= {'approved', 'skipped'},
            'pages': [_describe(local, i, p, photos[p['name']]) for i, p in enumerate(pages, 1)]}


def prepare(args):
    """Check the entire project before bootstrap can install CUDA or download weights."""
    if not getattr(args, 'project', None):
        if not args.capture or not args.out:
            raise ValueError('请指定 --project 或同时提供 --capture 和 --out。')
        return args
    if args.capture or args.out or args.runtime:
        raise ValueError('项目模式自动分配采集、输出和缓存目录，不能另外指定路径。')
    local, pages, _ = _inventory(args.project, initialize=False)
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
    runtime = local if local.name == '.runtime' else local / 'runtime'
    return Namespace(**(vars(args) | dict(capture=captures, out=runs / f'{index:03}',
                                         runtime=runtime, pages=pages)))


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

"""Expose the latest verified local profile without mixing private files into the Skill."""
import json
import os
from pathlib import Path
import re
import tempfile

import profiles
import release
from sample_archive import digest, ensure_dir, ordinary
from workspace import require_managed_dirs

GUIDE = """# 我的手写字库

## 写一页字

{entry}
生成的 PNG 在“手写输出”中，按文档名或时间分目录保存。每页一张，同名任务另起编号。
程序使用建库时的本机 Python 环境，请保留整个文件夹。

也可以在此项目里对 Agent 说“用本项目的个人字库把附件写成手写图片”。
没有 Windows 启动器时，Agent 仍可在本目录使用下列命令。请将输入文件名换成实际文件名。

~~~sh
python -B .runtime/scripts/bootstrap.py render --input 文章.txt
~~~

## 补样和备份

- 原始样本存放你的手写照片。新照片放入其中，交给 Agent 核对并重新建库。
- 个人字库是当前使用的版本。历史版本按原建库编号保留，回看旧版时可让 Agent 指定相应目录。
- .runtime 保存脚本、标注、切字、模型缓存和各次训练记录。试写图在 runs/编号/proof，报告在 runs/编号/report.json。
- 请勿公开本目录。跨设备使用时，只让 Agent 在你授权的私有仓库部署通用工具和核验过的成品字库。
"""


def _bank(folder):
    """Only archive folders containing exactly one valid, ordinary profile."""
    ordinary(folder, True)
    bank = profiles.read(folder)
    manifest = folder / 'manifest.json'
    expected = set(json.loads(manifest.read_bytes())['files']) | {'manifest.json'}
    if {ordinary(p).name for p in folder.iterdir()} != expected:
        raise ValueError('个人字库包含其他文件，请先检查，未覆盖。')
    return bank, digest(manifest)


def _state(root):
    runtime = ordinary(root / '.runtime', True)
    ordinary(runtime / 'project.json')
    path = runtime / 'current.json'
    folder = root / '个人字库'
    if not os.path.lexists(path):
        if os.path.lexists(folder):
            raise ValueError('项目已有同名个人字库，无法确认归属，已保留原件。')
        return None
    if ordinary(path).stat().st_size > 1024:
        raise ValueError('项目字库记录无效。')
    state = json.loads(path.read_bytes())
    if not isinstance(state, dict) or not re.fullmatch(r'[0-9]{3,9}', str(state.get('run'))):
        raise ValueError('当前字库版本号异常。')
    if not os.path.lexists(folder) or state.get('digest') != digest(
            ordinary(folder, True) / 'manifest.json', 4096):
        raise ValueError('当前字库已改变或缺失，请核对历史版本。')
    return state


def current(root):
    if not os.path.lexists(root / '.runtime' / 'project.json'):
        return None
    if _state(root) is None:
        raise ValueError('当前项目尚未建成个人字库，请先完成建库。')
    return root / '个人字库'


def _check_scripts(folder, allowed):
    if not os.path.lexists(folder):
        return
    for path in ordinary(folder, True).iterdir():
        if path.name == '__pycache__':
            ordinary(path, True)
        elif path in allowed:
            ordinary(path)
        elif path.name == 'sdt_core' and folder.name == 'scripts':
            _check_scripts(path, allowed)
        else:
            raise ValueError(f'发现未登记的项目程序 {path.name}，请先核对。')


def _runtime_files(runtime, *, install):
    """Use only the public allowlist. Never copy arbitrary files from the source project."""
    files = dict(release.public_files())
    _check_scripts(runtime / 'scripts', {runtime / n for n in files})
    for name, data in files.items():
        target = runtime / name
        folder = runtime
        for part in Path(name).parts[:-1]:
            folder = folder / part
            if install:
                ensure_dir(folder)
            elif os.path.lexists(folder):
                ordinary(folder, True)
        if os.path.lexists(target):
            same = digest(target, profiles.MAX_BYTES) == profiles.digest(data)
            if not same and (name.startswith(('scripts/','assets/')) or name == 'requirements.txt'):
                raise ValueError(f'项目文件 {name} 与当前版本不同。请核对后使用原项目工具续做或另建项目。')
        elif install:
            with target.open('xb') as stream:
                stream.write(data)


def preflight(root):
    """Detect conflicts before fetching weights or training."""
    require_managed_dirs(root)
    state = _state(root)
    if state:
        _bank(root / '个人字库')
        if os.path.lexists(root / '历史版本' / str(state['run'])):
            raise ValueError('历史版本目录已存在，请检查版本编号。')
    if os.path.lexists(root / '使用说明.md'):
        ordinary(root / '使用说明.md')
    _runtime_files(root / '.runtime', install=False)


def _swap(root, staged, marker, previous):
    live = root / '个人字库'
    if previous is not None:
        if os.path.lexists(previous):
            raise ValueError('历史版本目录已存在，请检查版本编号。')
        live.rename(previous)
    try:
        if os.path.lexists(live):
            raise FileExistsError(live)
        staged.rename(live)
        try:
            marker.replace(root / '.runtime' / 'current.json')
        except OSError:
            live.rename(staged)
            raise
    except OSError:
        if previous is not None and not os.path.lexists(live):
            previous.rename(live)
        raise


def _promote(root, run, state):
    source = run / 'profile'
    candidate, expected = _bank(source)
    previous = None
    if state:
        old, old_digest = _bank(root / '个人字库')
        if old_digest != state['digest']:
            raise ValueError('个人字库在更新期间发生变化。')
        if old.summary()['complete'] and not candidate.summary()['complete']:
            return {'promoted':False, 'reason':'本次只生成局部字库，原完整字库仍在使用。'}
        previous = root / '历史版本' / str(state['run'])
    with tempfile.TemporaryDirectory(dir=run) as tmp:
        staged = ensure_dir(Path(tmp) / 'profile')
        for file in source.iterdir():
            with (staged / file.name).open('xb') as output:
                output.write(profiles.ordinary(file).read_bytes())
        if _bank(staged)[1] != expected or _state(root) != state:
            raise ValueError('字库在更新期间发生变化，未切换。')
        marker = Path(tmp) / 'current.json'
        marker.write_bytes(profiles.encode({'run':run.name, 'digest':expected}))
        _swap(root, staged, marker, previous)
    return {'promoted':True, 'previous_profile':str(previous) if previous else None}


def finish(root, run):
    """Prepare the launcher and visible folders for a successful managed run."""
    import desktop
    root = ordinary(Path(root), True).resolve()
    require_managed_dirs(root)
    runtime = ordinary(root / '.runtime', True)
    runs = ordinary(runtime / 'runs', True)
    if ordinary(run, True).parent != runs or not re.fullmatch(r'[0-9]{3,9}', run.name):
        raise ValueError('只能启用本项目已核对的建库结果。')
    state = _state(root)
    ensure_dir(root / '历史版本')
    output = ensure_dir(root / '手写输出')
    _runtime_files(runtime, install=True)
    guide = root / '使用说明.md'
    if os.path.lexists(guide):
        ordinary(guide)
    update = _promote(root, run, state)
    launcher = desktop.install(root)
    entry = ('请确认建库结果显示入口可用，再双击“手写.exe”输入文字或拖入 TXT、Markdown、DOCX、文本型 PDF。'
             if launcher['available'] else '本次没有生成可用的 Windows 入口，请勿运行目录中的同名程序。请使用下方的 Agent 或命令行方式。')
    if not os.path.lexists(guide):
        with guide.open('x', encoding='utf-8') as stream:
            stream.write(GUIDE.format(entry=entry))
    return dict(update, current_profile=str(root/'个人字库'), output_dir=str(output),
                instructions=str(guide), desktop=launcher)

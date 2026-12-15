"""Local-only Windows launcher and the shared project output convention."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).absolute().parent
if __name__ == '__main__':
    # The launcher uses python -I; only add the packaged scripts directory.
    sys.path.insert(0, str(HERE))

import profiles
import render
import workspace


def output_path(root: Path, source: Path | None) -> Path:
    """Suggest an unused leaf. render.write reserves it exclusively."""
    parent = profiles.ordinary(root, True) / '手写输出'
    parent.mkdir(mode=0o700, exist_ok=True)
    workspace.require_private(parent)
    stem = source.stem if source is not None else ''
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', stem)[:64].strip(' .')
    if not stem or re.match(r'(?i)^(con|prn|aux|nul|(?:com|lpt)[0-9¹²³])(?:\.|$)', stem):
        stem = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    for index in range(1, 10001):
        leaf = parent / (stem if index == 1 else f'{stem}_{index}')
        if not os.path.lexists(leaf):
            return leaf
    raise ValueError('同名输出过多，请换个文档名。')


def _active(root):
    runtime = root / '.runtime'
    if os.path.lexists(runtime / 'project.json'):
        import project_layout
        return project_layout.current(root)
    record = runtime / 'desktop.json'
    meta = json.loads(profiles.ordinary(record).read_bytes()) if os.path.lexists(record) else {}
    if not isinstance(meta, dict) or meta.get('managed') or os.path.lexists(runtime / 'current.json'):
        raise ValueError('找不到建库记录，请在原项目中打开手写程序。')
    return root / '个人字库'


def _notice(report):
    generic = report['character_sources'].get('generic', 0)
    if not generic:
        return ''
    total = report['characters']
    subject = f'全部 {total} 个字符' if generic == total else f'{total} 个字符中有 {generic} 个'
    return subject + '使用通用字形，可请 Agent 补样。'


def _render(root, kind, value):
    """Serve the GUI, without consulting global or environment-selected profiles."""
    bank = profiles.read(_active(root))
    if kind == 'S':
        return 0, root, ''
    source = None
    if kind == 'F':
        source = Path(value)
        if (not source.is_absolute() or value.startswith(('//', '\\\\'))
                or ':' in value[len(source.drive):] or '\x00' in value):
            raise ValueError('请先把文档保存到本机。')
        text = render.read_text(source)
    elif kind == 'T' and value.strip():
        text = render.normalize_text(value)
    else:
        raise ValueError('请输入文字或拖入一份文档。')
    out = output_path(root, source)
    result = render.write(bank, text, out)
    return len(result['files']), out, _notice(result)


def request(root, kind, value):
    return _render(root, kind, value)[:2]


def _compiler():
    if sys.platform != 'win32':
        return None
    import ctypes
    folder = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetWindowsDirectoryW(folder, len(folder)):
        return None
    for arch in ('Framework64', 'Framework'):
        csc = Path(folder.value)/'Microsoft.NET'/arch/'v4.0.30319'/'csc.exe'
        if csc.is_file():
            return csc
    return None


def _compile(csc, stage, source):
    code = stage / 'desktop.cs'
    code.write_bytes(source)
    exe = stage / '手写.exe'
    command = [str(csc), '/nologo', '/codepage:65001', '/target:winexe', '/optimize+',
               '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll',
               '/out:' + str(exe), str(code)]
    subprocess.run(command, cwd=stage, capture_output=True, timeout=45,
                   check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return exe


def _digest(path):
    return hashlib.sha256(profiles.ordinary(path).read_bytes()).hexdigest()


def _previous(exe, python, record):
    if not any(os.path.lexists(f) for f in (exe, python, record)):
        return None
    if not all(os.path.lexists(f) for f in (exe, python, record)):
        raise ValueError('项目已有同名启动文件，已保留原件。')
    meta = json.loads(profiles.ordinary(record).read_bytes())
    if (not isinstance(meta, dict) or meta.get('format') != 'personal-handwriting-win-v1'
            or meta.get('exe') != _digest(exe) or meta.get('python') != _digest(python)):
        raise ValueError('启动文件已被修改，已保留原件。')
    return meta


def _install(root, csc):
    runtime = profiles.ordinary(profiles.ordinary(root, True)/'.runtime', True)
    exe, python, record = root/'手写.exe', runtime/'python.txt', runtime/'desktop.json'
    old = _previous(exe, python, record)
    script = profiles.ordinary(runtime/'scripts', True) / 'desktop.py'
    if _digest(script) != _digest(HERE / 'desktop.py'):
        raise ValueError('本地出图脚本与当前版本不匹配。')
    interpreter = str(Path(sys.executable).absolute()).encode('utf-8')
    key = hashlib.sha256(interpreter).hexdigest()
    source = (HERE/'desktop.cs').read_bytes().replace(b'@@PYTHON_DIGEST@@', key.encode())
    version = hashlib.sha256(source).hexdigest()
    managed = os.path.lexists(runtime / 'project.json')
    if old is not None and old.get('version') == version and old.get('managed') == managed:
        return exe
    with tempfile.TemporaryDirectory(dir=runtime) as temp:
        stage = Path(temp)
        binary = _compile(csc, stage, source)
        meta = dict(format='personal-handwriting-win-v1', version=version, managed=managed,
                    python=key, exe=_digest(binary))
        (stage / python.name).write_bytes(interpreter)
        (stage / record.name).write_bytes(profiles.encode(meta))
        if _previous(exe, python, record) != old:
            raise ValueError('启动文件在生成期间被更改，请核对。')
        for target in (exe, python, record):
            staged = stage / target.name
            # On Windows rename fails if an unrelated file has appeared meanwhile.
            if old is None:
                staged.rename(target)
            else:
                staged.replace(target)
    return exe


def install(root: Path) -> dict:
    """A profile stays usable through the CLI even if a launcher cannot be built."""
    try:
        csc = _compiler()
        if not csc:
            return dict(available=False, reason='手写.exe 需要 Windows 和 .NET Framework 4 编译器。')
        return dict(available=True, path=str(_install(root, csc)))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) \
            else '无法创建手写.exe，请检查启动文件、写入权限和 .NET Framework 环境。'
        return dict(available=False, reason=reason)


def main():
    try:
        data = sys.stdin.buffer.read(65537)
        if not 1 <= len(data) <= 65536:
            raise ValueError('输入过长或为空，请分段处理。')
        # Lowercase requests opt into a fourth field. Keep existing T/F/S launchers working.
        kind = chr(data[0])
        detail = kind in ('t', 'f')
        count, out, notice = _render(HERE.parent.parent, kind.upper() if detail else kind,
                                    data[1:].decode('utf8'))
        response = f'OK\t{count}\t{out.name}'
        if detail:
            response += '\t' + notice
    except ValueError as exc:
        response = 'ERROR\t' + ' '.join(str(exc).split())[:250]
    except (OSError, RuntimeError, ImportError):
        response = 'ERROR\t请检查个人字库、输入文档和输出目录权限。'
    sys.stdout.buffer.write(response.encode('utf8'))
    return 0 if response.startswith('OK\t') else 2


if __name__ == '__main__':
    sys.exit(main())

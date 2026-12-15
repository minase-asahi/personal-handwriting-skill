"""Run the handwriting CLI in a managed environment, starting with just Python."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import venv

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / 'requirements.txt'
TORCH = ['torch==2.13.0', 'torchvision==0.28.0']
TRAINING = ['einops==0.8.1', 'opencv-python-headless==4.13.0.92']
PROBE = """import importlib.metadata as metadata,sys
for pin in sys.argv[1:]:
    name, version = pin.split('==')
    if metadata.version(name).split('+')[0] != version:
        sys.exit(1)
import PIL,numpy,lxml.etree,pypdf
"""
ACCELERATOR = """
import torch,torchvision,einops,cv2
if {gpu}:
    torch.ones(1,device='cuda').add_(1).cpu()
"""
SAMPLE_PROBE = """
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
paths = [Path(p) for p in json.loads(sys.stdin.buffer.read())]
if sys.argv[2] == 'onboard':
    from onboard import samples
    count = len(samples(paths)[1])
else:
    from generate_sdt import usable_samples
    count = len(usable_samples(paths[0]))
print(count)
"""


def driver():
    """Read the maximum CUDA runtime advertised by the NVIDIA driver."""
    exe = shutil.which('nvidia-smi')
    if not exe or not Path(exe).is_absolute() or Path(exe).resolve().parent == Path.cwd().resolve():
        return None
    try:
        raw = subprocess.check_output([exe], stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(rb'\bCUDA(?: UMD)? Version:\s*(\d+)\.(\d+)', raw)
    return tuple(map(int, match.groups())) if match else None


def backend(device, version):
    if device != 'cpu' and version and sys.platform in ('linux', 'win32'):
        if version >= (13, 0):
            return 'cu130'
        if version >= (12, 6):
            return 'cu126'
    if device == 'cuda':
        raise ValueError('未检测到兼容的 NVIDIA 驱动，请检查 nvidia-smi 或使用已配好的 CUDA 环境。')
    return 'cpu'


def ready(python, pins, model, gpu):
    probe = PROBE
    if model:
        probe += ACCELERATOR.format(gpu=gpu)
    try:
        return subprocess.run([str(python), '-I', '-B', '-c', probe, *pins],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=90).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def install(python, *args):
    subprocess.run([str(python), '-I', '-m', 'pip', '--isolated', 'install',
                    '--disable-pip-version-check', '--only-binary=:all:', *args],
                   stdout=sys.stderr, check=True)


def environment(model, device):
    if sys.version_info[:2] not in ((3, 11), (3, 12)):
        raise ValueError('请用 Python 3.11 或 3.12 启动。')
    base = [s.strip() for s in BASE.read_text(encoding='utf8').splitlines()
            if s.strip() and not s.lstrip().startswith('#')]
    pins = base + (TORCH + TRAINING if model else [])
    # Reuse an already compatible interpreter, including an existing CUDA venv.
    if model and device != 'cpu' and ready(sys.executable, pins, True, True):
        return Path(sys.executable)
    kind = backend(device, driver() if model and device != 'cpu' else None)
    gpu = kind.startswith('cu')
    if not gpu and ready(sys.executable, pins, model, False):
        return Path(sys.executable)
    root = Path.home() / '.personal-handwriting'
    suffix = '-torch213' if model else ''
    folder = root / f"py{sys.version_info.major}{sys.version_info.minor}-{kind}{suffix}"
    for path in (root, folder):
        path.mkdir(exist_ok=True, mode=0o700)
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise ValueError("请使用普通目录保存运行环境。")
    python = folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(folder)
    if ready(python, pins, model, gpu):
        return python
    print(f"Preparing {kind} environment in {folder}", file=sys.stderr, flush=True)
    install(python, '-r', str(BASE), *(TRAINING if model else []))
    if model:
        index = [] if sys.platform == 'darwin' else [
            '--index-url', 'https://download.pytorch.org/whl/' + kind]
        install(python, *TORCH, *index)
    if not ready(python, pins, model, gpu):
        raise ValueError('运行环境或 CUDA 实测失败，请检查驱动和依赖。CPU 兼容模式可指定 --device cpu。')
    return python


def has_references(python, args):
    """Use the base environment to check actual ink before obtaining PyTorch."""
    paths = args.capture if args.action == 'onboard' else [args.samples]
    check = subprocess.run([str(python), '-I', '-B', '-c', SAMPLE_PROBE, str(HERE), args.action],
                           input=json.dumps(list(map(str,paths))).encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=180)
    if check.returncode or not check.stdout.strip().isdigit():
        raise ValueError('样本预检失败，请检查采集记录、PNG 和目录权限。')
    return int(check.stdout) > 0


def main(argv):
    from handwriting import parser
    args = parser().parse_args(argv)
    if args.action in ('fetch', 'prepare'):
        python = Path(sys.executable)
    else:
        if args.action == 'onboard':
            from workspace import prepare
            args = prepare(args)
        python = environment(False, 'cpu')
        if args.action in ('onboard','expand') and has_references(python,args):
            python = environment(True, args.device)
    return subprocess.call([str(python), '-E', '-s', '-B', str(HERE/'handwriting.py'), *argv])


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({'error': str(exc)[:320]}))
        sys.exit(2)

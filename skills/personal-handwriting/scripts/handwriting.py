"""One entry point for photo capture, personal banks, rendering and private publishing."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def selection_file():
    return Path.home() / '.personal-handwriting' / 'active.json'


def select(path):
    """Remember one verified version, never copy glyphs or edit an old profile."""
    import profiles
    target = selection_file()
    if path is None:
        if target.parent.exists():
            profiles.ordinary(target.parent, True)
        target.unlink(missing_ok=True)
        return {'cleared': True}
    path = path.expanduser().absolute()
    summary = profiles.read(path).summary()
    data = {'path':str(path), 'manifest':profiles.digest((path/'manifest.json').read_bytes())}
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    profiles.ordinary(target.parent, True)
    tmp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    try:
        with tmp:
            tmp.write(profiles.encode(data))
        os.replace(tmp.name, target)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    result = {'selected':str(path), 'profile':summary}
    if current(None) != path:
        result['warning'] = '当前环境或项目已指定其他字库。此处请用 --profile 指定新版本。'
    return result


def current(explicit):
    if explicit:
        return explicit.expanduser()
    # Only --profile can override the writer of a managed local project.
    root = Path.cwd()
    if os.path.lexists(root / '.runtime' / 'project.json'):
        import project_layout
        return project_layout.current(root)
    if (ROOT/'profile').exists():
        return ROOT/'profile'
    configured = os.environ.get('HANDWRITING_PROFILE')
    if configured:
        return Path(configured).expanduser()
    project = root/'.agents'/'skills'/'personal-handwriting'/'profile'
    if project.is_dir():
        return project
    config = selection_file()
    if config.exists() or config.is_symlink():
        import profiles
        try:
            if profiles.ordinary(config).stat().st_size > 32768:
                raise ValueError
            data = json.loads(config.read_bytes())
            selected = Path(data['path'])
            if not selected.is_absolute():
                raise ValueError
            manifest = profiles.ordinary(selected / 'manifest.json')
            if profiles.digest(manifest.read_bytes()) != data['manifest']:
                raise ValueError
            return selected
        except (KeyError, TypeError, ValueError, OSError):
            raise ValueError('默认字库已移动或改变。请用 use --profile DIR 重新选择，或用 use --clear 取消。') from None
    default = Path.home()/'.personal-handwriting'/'current'
    local = root/'handwriting-profiles'/'current'
    return local if not default.exists() and local.is_dir() else default


def packages():
    return {name:importlib.util.find_spec(name) is not None
            for name in ('PIL','numpy','lxml','pypdf','torch','torchvision','einops')}


def doctor(path, runtime, *, samples=None, pillow_available=True):
    env = packages()
    info = {'python':sys.version.split()[0], 'packages':env, 'github_cli':bool(shutil.which('gh')),
            'profile':None, 'profile_path':str(path.resolve()), 'generic':None}
    if pillow_available and env['PIL']:
        import profiles
        info['generic'] = len(profiles.standard())
        if path.exists():
            info['profile'] = profiles.read(path).summary()
    else:
        env['PIL'] = False
        info.update(pillow_error())
    if runtime or samples:
        from runtime import diagnose
        info.update(diagnose(runtime, samples, env))
    return info


def pillow_error():
    return {'error': '无法加载 Pillow，请用当前 Python 安装或修复依赖后重试。',
            'module': 'PIL', 'requirements': str(ROOT / 'requirements.txt')}


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cmds = cli.add_subparsers(dest='action', required=True)

    def command(name, *fields, optional=()):
        task = cmds.add_parser(name)
        for f in fields:
            task.add_argument('--'+f, type=Path, required=f not in ('profile','grid',*optional))
        return task

    diag = command('doctor','profile')
    diag.add_argument('--runtime', type=Path)
    diag.add_argument('--samples', type=Path)
    command('prepare', 'runtime', 'checkpoint', 'template')
    command('fetch').add_argument('--runtime', type=Path)
    from workspace import REASONS
    project = command('workspace', 'root')
    project.add_argument('--move-originals', action='store_true',
                         help='经明确授权，将专用项目顶层的样本移入原始样本。默认复制并保留原件。')
    action = project.add_mutually_exclusive_group()
    for name in ('capture', 'approve', 'skip'):
        action.add_argument('--' + name, type=int, metavar='PAGE')
    project.add_argument('--reason', choices=REASONS)
    full = command('onboard')
    full.add_argument('--mode', choices=('model','ink'), default='model',
                      help='默认训练并导出模型字形。ink 保留亲笔优先的兼容流程。')
    full.add_argument('--project', type=Path, help='从项目清单自动获取全部已核对的采集目录')
    full.add_argument('--out', type=Path)
    full.add_argument('--supplement', default='', help='明确允许加入的已核对、模型字表外的亲笔字符')
    full.add_argument('--capture', type=Path, action='append',
                      help='经核对的 capture 目录，多张照片可重复')
    full.add_argument('--runtime', type=Path)
    full.add_argument('--device', choices=('auto','cpu','cuda'), default='auto')
    full.add_argument('--batch', type=int, default=32)
    full.add_argument('--create-private', metavar='OWNER/REPO',
                      help='明确授权后新建本人私库并上传程序和字库，拒绝覆盖')
    use = command('use').add_mutually_exclusive_group(required=True)
    use.add_argument('--profile', type=Path)
    use.add_argument('--clear', action='store_true')
    command('capture','photo','spec','out')
    expand = command('expand','runtime','samples','out')
    expand.add_argument('--preview')
    expand.add_argument('--device',choices=('auto','cpu','cuda'),default='auto')
    expand.add_argument('--batch',type=int,default=8)
    build = command('build','out')
    build.add_argument('--ink', action='append', type=Path, default=[])
    build.add_argument('--extend', type=Path)
    build.add_argument('--supplement', default='', help='只补指定的无法显示的字，保留其余模型字形')
    build.add_argument('--from-skill', type=Path)
    build.add_argument('--sdt', type=Path)
    build.add_argument('--omit', default='')
    build.add_argument('--replace', default='', help='用本次采集替换这些字的全部旧写法')
    build.add_argument('--remove', default='', help='从新版本移除这些字的亲笔样本')
    check = command('check','input','grid')
    source = check.add_mutually_exclusive_group()
    source.add_argument('--profile', type=Path)
    source.add_argument('--blank', action='store_true', help='从零开始制作采样纸')
    coverage = check.add_mutually_exclusive_group()
    coverage.add_argument('--personal',action='store_true',help='查无直接字形且无单字训练记录的字符')
    coverage.add_argument('--direct-only',action='store_true',help='只认保留的原始字形')
    img = command('render','input','profile','out','grid',optional=('out',))
    img.add_argument('--format', choices=('auto','note','a4'), default='auto')
    img.add_argument('--paper', choices=('plain','ruled'), default='plain')
    img.add_argument('--ink', choices=('black','blue'), default='black')
    img.add_argument('--seed', type=int, default=7)
    img.add_argument('--transparent', action='store_true')
    command('package','out')
    deploy = command('deploy','profile')
    deploy.add_argument('--repo',required=True)
    deploy.add_argument('--create',action='store_true')
    deploy.add_argument('--allow-partial', action='store_true')
    deploy.add_argument('--apply',action='store_true')
    deploy.add_argument('--confirm')
    return cli


def run(args):
    if args.action == 'doctor':
        return doctor(current(args.profile), args.runtime, samples=args.samples)
    if args.action == 'use':
        return select(args.profile)
    if args.action == 'prepare':
        from runtime import prepare
        return prepare(args.runtime, args.checkpoint, args.template)
    if args.action == 'workspace':
        from workspace import workspace
        return workspace(args)
    import profiles
    import release
    import render

    if args.action == 'onboard':
        from onboard import onboard
        from workspace import prepare as prepare_project
        return onboard(prepare_project(args))
    if args.action == 'expand':
        from runtime import diagnose
        state = diagnose(args.runtime, args.samples, packages())
        if state['issues']:
            return {'error':'扩字准备未完成。' + ' '.join(state['issues']), 'diagnostics':state}
        from generate_sdt import generate
        return generate(args)
    if args.action == 'capture':
        from capture import capture
        return capture(args.photo, args.spec, args.out)
    if args.action == 'build':
        return profiles.build(args.out, inks=args.ink, extend=args.extend,
                              legacy=args.from_skill, trajectories=args.sdt, omit=args.omit,
                              replace=args.replace, remove=args.remove, supplement_keys=args.supplement)
    if args.action == 'package':
        return release.package(args.out)
    path = None if getattr(args, 'blank', False) else current(args.profile)
    if args.action == 'deploy':
        return release.deploy(path,args.repo,create=args.create,apply=args.apply,confirm=args.confirm,
                              allow_partial=args.allow_partial)
    # Only the unconfigured default may start empty. Never mask a broken bank
    # or a typo in an explicit path by silently switching to a different writer.
    blank = path is None or (not args.profile and not os.environ.get('HANDWRITING_PROFILE')
                             and not path.exists() and not path.is_symlink())
    bank = profiles.Bank({}, {}, {}) if blank else profiles.read(path)
    text = render.read_text(args.input)
    if args.action == 'check':
        return {**render.check(bank,text,args.grid,personal=args.personal,
                               direct_only=args.direct_only), 'blank':blank}
    target = args.out
    if target is None:
        if path is None or path.absolute() != Path.cwd() / '个人字库':
            raise ValueError('请指定 --out，或在已建库的本地项目中运行。')
        import desktop
        target = desktop.output_path(Path.cwd(), args.input)
    out = target.resolve()
    grid = args.grid or target.absolute().with_name(target.absolute().name + '-missing')
    if grid.resolve() == out or out in grid.resolve().parents:
        raise ValueError('请将补写表保存在出图目录之外。')
    info = render.check(bank, text, grid, automatic=args.grid is None)
    if info['missing']:
        return {**info, 'blank':blank, 'error':'缺字，请先补写 ' + info['missing'][:120]}
    if blank:
        personal = render.check(bank, text, grid, personal=True, automatic=args.grid is None)
        return {**personal, 'blank':True, 'error':'尚未建库。这些字有通用写法，请先采集本人的笔迹。'}
    return render.write(bank,text,target,style=args.format,paper=args.paper,ink=args.ink,
                        seed=args.seed,transparent=args.transparent)


def execute(args):
    if args.action in ('fetch','prepare'):
        try:
            if args.action == 'fetch':
                from resources import cache_root, fetch
                return fetch(args.runtime or cache_root())
            return run(args)
        except (ValueError, OSError, RuntimeError) as exc:
            return {'error': str(exc)[:320]}
    # Keep --help and environment diagnostics available in a fresh interpreter.
    try:
        from PIL import Image
    except ImportError:
        if args.action == 'doctor':
            return doctor(args.profile or ROOT/'profile', args.runtime,
                          samples=args.samples, pillow_available=False)
        return pillow_error()
    try:
        result = run(args)
    except FileExistsError:
        result = {'error':'目标目录或文件已存在，请使用新名称，已有内容未覆盖。'}
    except FileNotFoundError as exc:
        result = {'error':'缺少个人字库、资源或输入文件。请检查路径或先建库。','path':str(exc.filename)}
    except ModuleNotFoundError as exc:
        result = {'error':'当前环境缺少组件，请先检查依赖。','module':exc.name}
    except (ValueError, OSError, Image.DecompressionBombError, RuntimeError, ImportError) as exc:
        result = {'error':str(exc)[:320]}
    return result


def main(argv=None):
    result = execute(parser().parse_args(argv))
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result.get('error') or result.get('missing') else 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())

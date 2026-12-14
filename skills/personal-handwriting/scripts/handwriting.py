"""One entry point for photo capture, personal banks, rendering and private publishing."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def current(explicit):
    if explicit:
        return explicit
    if (ROOT/'profile').exists():
        return ROOT/'profile'
    configured = os.environ.get('HANDWRITING_PROFILE')
    if configured:
        return Path(configured).expanduser()
    project = Path.cwd()/'.agents'/'skills'/'personal-handwriting'/'profile'
    if project.is_dir():
        return project
    default = Path.home()/'.personal-handwriting'/'current'
    local = Path.cwd()/'handwriting-profiles'/'current'
    return local if not default.exists() and local.is_dir() else default


def doctor(path, runtime, *, pillow_available=True):
    env = {name:importlib.util.find_spec(name) is not None
           for name in ('PIL','numpy','lxml','pypdf','torch','torchvision','einops')}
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
    if runtime:
        model = runtime/'model'
        return {**info, 'checkpoint_present':(model/'checkpoint-iter199999.pth').is_file(),
                'template_present':any((model/f).is_file() for f in ('templates.npz','Chinese_content.pkl'))}
    return info


def pillow_error():
    return {'error': '无法加载 Pillow，请用当前 Python 安装或修复依赖后重试。',
            'module': 'PIL', 'requirements': str(ROOT / 'requirements.txt')}


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cmds = cli.add_subparsers(dest='action', required=True)

    def command(name, *fields):
        task = cmds.add_parser(name)
        for f in fields:
            task.add_argument('--'+f, type=Path, required=f not in ('profile','grid'))
        return task

    command('doctor','profile').add_argument('--runtime', type=Path)
    command('capture','photo','spec','out')
    expand = command('expand','runtime','samples','out')
    expand.add_argument('--preview')
    expand.add_argument('--device',choices=('auto','cpu','cuda'),default='auto')
    expand.add_argument('--batch',type=int,default=8)
    build = command('build','out')
    build.add_argument('--ink', action='append', type=Path, default=[])
    build.add_argument('--extend', type=Path)
    build.add_argument('--from-skill', type=Path)
    build.add_argument('--sdt', type=Path)
    build.add_argument('--omit', default='')
    command('check','input','profile','grid').add_argument('--personal',action='store_true')
    img = command('render','input','profile','out')
    img.add_argument('--format', choices=('auto','note','a4'), default='auto')
    img.add_argument('--paper', choices=('plain','ruled'), default='plain')
    img.add_argument('--ink', choices=('black','blue'), default='black')
    img.add_argument('--seed', type=int, default=7)
    img.add_argument('--transparent', action='store_true')
    command('package','out')
    deploy = command('deploy','profile')
    deploy.add_argument('--repo',required=True)
    deploy.add_argument('--create',action='store_true')
    deploy.add_argument('--apply',action='store_true')
    deploy.add_argument('--confirm')
    return cli


def run(args):
    if args.action == 'doctor':
        return doctor(current(args.profile), args.runtime)
    import profiles
    import release
    import render

    if args.action == 'expand':
        from generate_sdt import generate
        return generate(args)
    if args.action == 'capture':
        from capture import capture
        return capture(args.photo, args.spec, args.out)
    if args.action == 'build':
        return profiles.build(args.out, inks=args.ink, extend=args.extend,
                              legacy=args.from_skill, trajectories=args.sdt, omit=args.omit)
    if args.action == 'package':
        return release.package(args.out)
    path = current(args.profile)
    if args.action == 'deploy':
        return release.deploy(path,args.repo,create=args.create,apply=args.apply,confirm=args.confirm)
    bank = profiles.read(path)
    text = render.read_text(args.input)
    if args.action == 'check':
        return render.check(bank,text,args.grid,personal=args.personal)
    return render.write(bank,text,args.out,style=args.format,paper=args.paper,ink=args.ink,
                        seed=args.seed,transparent=args.transparent)


def execute(args):
    # Keep --help and environment diagnostics available in a fresh interpreter.
    try:
        from PIL import Image
    except ImportError:
        if args.action == 'doctor':
            return doctor(current(args.profile), args.runtime, pillow_available=False)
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

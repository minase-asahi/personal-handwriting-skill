"""One complete build from one or more reviewed captures, optionally to a new private repo."""
from argparse import Namespace
from pathlib import Path
import json
import tempfile

import generate_sdt
import profiles
import release
import render
import resources
import typeset
from runtime import reference_warnings
from selection import check_training_images, select, sample_counts
from workspace import report_pages

PROOF = '窗外的风停了，山间还有薄雾。\n合上书，明天再写一页。'


def _managed(args):
    project = getattr(args, 'project', None)
    return project is not None and args.runtime == project.resolve() / '.runtime'


def _deliver(args, report):
    import project_layout
    try:
        result = project_layout.finish(args.project, args.out)
    except (OSError, ValueError) as exc:
        return dict(report, error=f'本次字库和试写已保存，项目交付未完成。{str(exc)[:240]}',
                    next='保留本次 profile，核对项目文件后再继续，未部署。')
    notes = [] if result['promoted'] else [result['reason']]
    if not result['desktop']['available']:
        notes.append(result['desktop']['reason'])
    return {**report, **result, 'warnings': [*report['warnings'], *notes]}


def samples(captures, *, balanced=True):
    """Preserve the public preflight interface. Both modes balance across pages."""
    chosen = select(captures)
    return chosen.inks, chosen.refs


def _deployment(profile, repo):
    target = {}
    try:
        plan = release.deploy(profile, repo, create=True)
        target = {'target': repo}
        receipt = release.deploy(profile, repo, create=True, apply=True, confirm=plan['confirm'])
        fields = ('applied', 'created', 'url', 'sha', 'branch')
        return {'deployment': {k: receipt[k] for k in fields}}
    except (ValueError, OSError, RuntimeError) as exc:
        # Never echo rejected arguments or unfiltered transport errors into the report.
        if not target:
            return dict(error='字库已保存，私库部署预演未通过。请检查仓库名、字库与文件清单。',
                        next='修正后仅重试 deploy，不必重新扩字。')
        detail = ('目标仓库已存在，未修改。' if str(exc).startswith('目标仓库已存在')
                  else '请检查 GitHub 登录、权限、网络和远端版本。')
        return dict(target, error='字库已保存，私库部署未核实。' + detail,
                    next='核对远端状态后仅重试 deploy，不必重新扩字。')


def _report_bytes(report):
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode('utf8')


def _save_and_deploy(args, report):
    """Keep a complete build record even if publishing or the final write is interrupted."""
    if args.create_private and report['mode'] == 'partial' and not report.get('error'):
        report = dict(report, error='已保存局部字库，未部署。请先补充可用汉字样本。')
    path = args.out / 'report.json'
    initial = _report_bytes(report)
    with path.open('xb') as stream:
        stream.write(initial)
    if not args.create_private or report.get('error'):
        return report

    result = {**report, **_deployment(args.out / 'profile', args.create_private)}
    try:
        with tempfile.TemporaryDirectory(dir=args.out) as temp:
            staged = Path(temp) / path.name
            staged.write_bytes(_report_bytes(result))
            if profiles.ordinary(path).read_bytes() != initial:
                raise ValueError('本地报告已改变。')
            staged.replace(path)
    except (OSError, ValueError):
        note = '无法更新 report.json，请保存本次命令输出并核对远端，勿重复创建仓库。'
        return dict(result, warnings=[*result['warnings'], note])
    return result


def _report(args, chosen, built, generation, training, resources_used=None, unmodeled=''):
    profile = args.out / 'profile'
    bank = profiles.read(profile)
    n = len(chosen.refs)
    text = PROOF if n else ' '.join(sorted(bank.direct)[:12])
    if n and not any(bank.source(c) == 'sdt' for c in text):
        text += '\n' + ''.join(c for c in sorted(bank.generated) if c not in bank.direct)[:8]
    if n and args.mode == 'model':
        text += '\nNotes 2026, A + B = 3.'
    proof = render.write(bank, text, args.out / 'proof', style='note')
    counts = chosen.counts if args.mode == 'model' else dict(chosen.counts,validation_han=0,test_han=0)
    variants = {k:built[k] for k in ('duplicate_variants', 'dropped_variants')}
    warnings = reference_warnings(n)
    pages = report_pages(args, chosen)
    if variants['dropped_variants'] or any(page['dropped_variants'] for page in pages):
        warnings = [*warnings, '同一标签超过 64 个写法，详见 pages 和 variants。']
    if unmodeled:
        warnings = [*warnings, '部分已采集字符仍无法显示，请检查 unmodeled。']
    report = dict(profile=str(profile.resolve()), summary=bank.summary(), references=n,
                  mode=args.mode if n else 'partial', training=training, sample_counts=counts,
                  pages=pages, reference_pages=sum(p['references'] > 0 for p in pages),
                  variants=variants, warnings=warnings, resources=resources_used, generation=generation,
                  unmodeled=unmodeled, proof=proof, proof_text=text)
    if _managed(args):
        report = _deliver(args, report)
    return _save_and_deploy(args, report)


def _partial(args, chosen):
    built = profiles.build(args.out / 'profile', inks=chosen.inks)
    return _report(args, chosen, built, dict(skipped=True, characters=0, references=0),
                   dict(skipped=True, reason='no_usable_han'))


def _fit(args, chosen, root, traces, device):
    from adapt import train
    source = root / 'training'
    built = profiles.build(source, inks=chosen.inks, trajectories=traces)
    inputs = profiles.read(source)
    extra = {}
    if chosen.validation or chosen.test:
        extra = dict(validation=chosen.validation, test=chosen.test)
    fitted, training = train(inputs, chosen.refs, device, **extra)
    if fitted.direct or len(fitted.pressure) != len(fitted.generated):
        raise ValueError('模型字库包含原图或笔宽数据不完整，未部署。')
    if args.supplement:
        fitted = profiles.supplement(fitted, inputs.direct, args.supplement)
    unmodeled = ''.join(sorted(k for k in inputs.direct if len(k)==1 and fitted.source(k)=='missing'))
    profiles.save(fitted, args.out / 'profile')
    return built, training, unmodeled


def _generate(args, chosen, root, runtime):
    folder = root / 'references'
    folder.mkdir()
    for char, path in chosen.refs.items():
        (folder / f'{ord(char):04X}.png').write_bytes(path.read_bytes())
    traces = root / 'sdt.json.gz'
    result = generate_sdt.generate(Namespace(runtime=runtime, samples=folder, out=traces,
                                            device=args.device, batch=args.batch, preview=None))
    if result['characters'] != 6763 or result['preview'] or result['references'] != len(chosen.refs):
        raise ValueError('模型没有生成完整字表，未部署。')
    if args.mode == 'model':
        return result, *_fit(args, chosen, root, traces, result['device'])
    built = profiles.build(args.out / 'profile', inks=chosen.inks, trajectories=traces)
    return result, built, dict(skipped=True, reason='ink_mode'), ''


def onboard(args):
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError
    if not 1 <= args.batch <= 32:
        raise ValueError('batch 应在 1 至 32 之间。')
    if _managed(args):
        import project_layout
        project_layout.preflight(args.project.resolve())
    chosen = select(args.capture)
    if args.supplement and (args.mode != 'model' or not chosen.refs):
        raise ValueError('--supplement 只适用于有汉字参考的模型版。')
    if not chosen.refs:
        return _partial(args, chosen)
    if args.mode == 'model':
        check_training_images(chosen)
    runtime = args.runtime or resources.cache_root()
    model = resources.fetch(runtime)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    profile = args.out / 'profile'
    with tempfile.TemporaryDirectory(dir=args.out) as staging:
        result, built, training, unmodeled = _generate(args, chosen, Path(staging), runtime)

    bank = profiles.read(profile)
    if not bank.summary()['complete'] or (args.mode == 'ink' and not bank.direct):
        raise ValueError('字库复查失败，未部署。')
    if args.mode == 'model' and set(bank.direct) != set(args.supplement):
        raise ValueError('模型字库包含未指定的原始字形，未部署。')
    return _report(args, chosen, built, result, training, model, unmodeled)

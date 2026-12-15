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
    with (args.out / 'report.json').open('x', encoding='utf8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return report


def _partial(args, chosen):
    built = profiles.build(args.out / 'profile', inks=chosen.inks)
    report = _report(args, chosen, built, dict(skipped=True, characters=0, references=0),
                     dict(skipped=True, reason='no_usable_han'))
    if args.create_private and not report.get('error'):
        report['error'] = '已保存局部字库，未部署。请先补充可用汉字样本。'
    return report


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
    report = _report(args, chosen, built, result, training, model, unmodeled)
    if args.create_private and not report.get('error'):
        repo = args.create_private
        try:
            plan = release.deploy(profile, repo, create=True)
            receipt = release.deploy(profile, repo, create=True, apply=True, confirm=plan['confirm'])
            report['deployment'] = {k:receipt[k] for k in ('applied','created','url','sha','branch')}
        except (ValueError, OSError, RuntimeError) as exc:
            report.update(error=f'字库已保存，私库部署未核实。{str(exc)[:240]}',
                          target=repo, next='核对远端状态后仅重试 deploy，不必重新扩字。')
    return report

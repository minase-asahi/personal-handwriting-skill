"""One complete build from one or more reviewed captures, optionally to a new private repo."""
from argparse import Namespace
from pathlib import Path
import re
import tempfile
from PIL import Image

import generate_sdt
import profiles
import release
import render
import resources
import typeset
from runtime import MAX_REFERENCES, reference_warnings, usable_han

PROOF = '窗外的风停了，山间还有薄雾。\n合上书，明天再写一页。'


def _candidates(folder, labels):
    directory = profiles.ordinary(folder / 'samples', True)
    for path in sorted(directory.glob('*.png')):
        match = re.fullmatch(r'[0-9]{3}-([0-9A-F]{4,6})\.png', path.name)
        if not match or int(match[1], 16) > 0x10ffff:
            raise ValueError('请使用 capture 返回的原始采集目录。')
        char = chr(int(match[1], 16))
        if char not in labels:
            raise ValueError('参考图与采集记录不匹配。')
        yield char, path


def _selection(captures):
    """Take one usable new Hanzi per page and pass, retaining all verified ink files."""
    inks = [profiles.ordinary(profiles.ordinary(d, True) / 'ink.json') for d in captures]
    labels = [set(profiles.checked(typeset.load(ink))) for ink in inks]
    pages = [_candidates(ink.parent, keys) for ink,keys in zip(inks,labels,strict=True)]
    result = {}
    while pages and len(result) < MAX_REFERENCES:
        active = []
        for page in pages:
            for char, path in page:
                if char in result or not usable_han(char):
                    continue
                profiles.ordinary(path)
                try:
                    generate_sdt.read_sample(path)
                except (ValueError, OSError, Image.DecompressionBombError):
                    continue
                result[char] = path
                active.append(page)
                break
            if len(result) >= MAX_REFERENCES:
                break
        pages = active
    return inks, result, sample_counts(set().union(*labels),len(result))


def samples(captures, *, balanced=True):
    """Both workflows now use balanced selection. Keep the legacy keyword for callers."""
    return _selection(captures)[:2]


def sample_counts(keys, selected):
    han = sum(len(k)==1 and ('\u3400' <= k <= '\u9fff' or '\U00020000' <= k <= '\U000323af') for k in keys)
    digits = sum(len(k)==1 and k in '0123456789' for k in keys)
    letters = sum(len(k)==1 and k.isascii() and k.isalpha() for k in keys)
    words = sum(len(k)>1 for k in keys)
    return dict(han=han, digits=digits, letters=letters, words=words,
                symbols=len(keys)-han-digits-letters-words,
                selected_han=selected, reference_limit=MAX_REFERENCES)


def _partial(args, inks, counts):
    profile = args.out / 'profile'
    profiles.build(profile, inks=inks)
    bank = profiles.read(profile)
    text = ' '.join(sorted(bank.direct)[:12])
    proof = render.write(bank,text,args.out/'proof',style='note')
    report = dict(profile=str(profile.resolve()), summary=bank.summary(), references=0,
                  sample_counts=counts, warnings=reference_warnings(0), proof=proof, proof_text=text,
                  generation=dict(skipped=True,characters=0,references=0))
    if getattr(args,'project',None):
        from workspace import report_pages
        report['pages'] = report_pages(args, {}, report['summary'], counts)
    if args.create_private:
        report['error'] = '已保存局部字库，未部署。请先补充可用汉字样本。'
    return report


def onboard(args):
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError
    if not 1 <= args.batch <= 32:
        raise ValueError('batch 应在 1 至 32 之间。')
    inks, refs, counts = _selection(args.capture)
    if not refs:
        return _partial(args, inks, counts)

    runtime = args.runtime or resources.cache_root()
    model = resources.fetch(runtime)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    profile = args.out / 'profile'
    with tempfile.TemporaryDirectory(dir=args.out) as staging:
        root = Path(staging)
        folder = root / 'references'
        folder.mkdir()
        for char, path in refs.items():
            (folder / f'{ord(char):04X}.png').write_bytes(path.read_bytes())
        traces = root / 'sdt.json.gz'
        result = generate_sdt.generate(Namespace(runtime=runtime, samples=folder, out=traces,
                                                device=args.device, batch=args.batch, preview=None))
        if result['characters'] != 6763 or result['preview'] or result['references'] != len(refs):
            raise ValueError('模型没有生成完整字表，未部署。')
        if args.mode == 'model':
            from adapt import train
            source = root / 'training'
            profiles.build(source, inks=inks, trajectories=traces)
            fitted, training = train(profiles.read(source), refs, result['device'])
            profiles.save(fitted, profile)
        else:
            training = {'skipped': True}
            profiles.build(profile, inks=inks, trajectories=traces)

    bank = profiles.read(profile)
    if not bank.summary()['complete'] or (args.mode == 'ink' and not bank.direct):
        raise ValueError('字库复查失败，未部署。')
    if args.mode == 'model' and (bank.direct or len(bank.pressure) != len(bank.generated)):
        raise ValueError('模型字库包含原图或笔宽数据不完整，未部署。')
    text = PROOF
    if not any(bank.source(c) == 'sdt' for c in text):
        text += '\n' + ''.join(c for c in sorted(bank.generated) if c not in bank.direct)[:8]
    if args.mode == 'model':
        text += '\nNotes 2026, A + B = 3.'
    proof = render.write(bank, text, args.out / 'proof', style='note')
    report = {'profile': str(profile.resolve()), 'summary': bank.summary(), 'references': len(refs),
              'mode': args.mode, 'training': training,
              'sample_counts': counts, 'warnings': reference_warnings(len(refs)),
              'resources': model, 'generation': result, 'proof': proof, 'proof_text': text}
    if getattr(args, 'project', None):
        from workspace import report_pages
        report['pages'] = report_pages(args, refs, report['summary'], counts)
    if args.create_private:
        repo = args.create_private
        try:
            plan = release.deploy(profile, repo, create=True)
            receipt = release.deploy(profile, repo, create=True, apply=True, confirm=plan['confirm'])
            report['deployment'] = {k:receipt[k] for k in ('applied','created','url','sha','branch')}
        except (ValueError, OSError, RuntimeError) as exc:
            report.update(error=f'字库已保存，私库部署未核实。{str(exc)[:240]}',
                          target=repo, next='核对远端状态后仅重试 deploy，不必重新扩字。')
    return report

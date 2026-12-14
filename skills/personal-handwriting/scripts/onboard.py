"""One complete build from one or more reviewed captures, optionally to a new private repo."""
from argparse import Namespace
from itertools import chain, zip_longest
from pathlib import Path
import re
import tempfile

import generate_sdt
import profiles
import release
import render
import resources
import sheets
import typeset

EXTRA = '山川湖海日月星辰春风夏雨松竹梅兰东西南北秋水长天落霞清晨夜色远近'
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


def samples(captures, *, balanced=False):
    """In project mode take turns across pages. Always retain every reviewed ink file."""
    inks = [profiles.ordinary(profiles.ordinary(d, True) / 'ink.json') for d in captures]
    pages = [_candidates(ink.parent, set(profiles.checked(typeset.load(ink)))) for ink in inks]
    candidates = chain.from_iterable(zip_longest(*pages) if balanced else pages)
    result = {}
    for candidate in candidates:
        if candidate is None:
            continue
        char, path = candidate
        if char in result or len(result) >= 64:
            continue
        profiles.ordinary(path)
        try:
            generate_sdt.read_sample(path)
        except ValueError:
            continue
        result[char] = path
    return inks, result


def onboard(args):
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError
    if not 1 <= args.batch <= 32:
        raise ValueError('batch 应在 1 至 32 之间。')
    inks, refs = samples(args.capture, balanced=bool(getattr(args, 'project', None)))
    if len(refs) < 15:
        need = 15 - len(refs)
        extra = ''.join(c for c in EXTRA if c not in refs)[:need]
        return {'error': f'还需 {need} 个不同的清晰汉字。', 'references': len(refs),
                'suggested': extra, **sheets.write_sheets(extra, args.out / 'extra')}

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
        if result['characters'] != 6763 or result['preview']:
            raise ValueError('模型没有生成完整字表，未部署。')
        profiles.build(profile, inks=inks, trajectories=traces)

    bank = profiles.read(profile)
    if not bank.summary()['complete'] or not bank.direct:
        raise ValueError('字库复查失败，未部署。')
    text = PROOF
    if not any(bank.source(c) == 'sdt' for c in text):
        text += '\n' + ''.join(c for c in sorted(bank.generated) if c not in bank.direct)[:8]
    proof = render.write(bank, text, args.out / 'proof', style='note')
    report = {'profile': str(profile.resolve()), 'summary': bank.summary(), 'references': len(refs),
              'resources': model, 'generation': result, 'proof': proof, 'proof_text': text}
    if getattr(args, 'project', None):
        from workspace import report_pages
        report['pages'] = report_pages(args, refs, report['summary'])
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

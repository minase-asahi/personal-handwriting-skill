"""Build isolated release trees from an explicit allowlist, never from a user's whole directory."""
from pathlib import Path
import tempfile
import zipfile
import profiles
import publish

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ('desktop', 'project_layout', 'sample_archive',
           'selection', 'adapt', 'fit_han', 'stroke', 'fit_mixed', 'fit_latin', 'pressure', 'latin_layout',
           'bootstrap', 'onboard', 'resources', 'sdt_fast', 'capture', 'generate_sdt', 'handwriting', 'ingest', 'mixed', 'photo_ops', 'profiles',
           'publish', 'release', 'render', 'runtime', 'sdt', 'sheets', 'typeset', 'workspace')
CORE = ('__init__.py', 'encoder.py', 'gmm.py', 'model.py', 'transformer.py', 'LICENSE')
PUBLIC = (
    'SKILL.md', 'LICENSE', 'agents/openai.yaml', 'requirements.txt', 'assets/base.json.gz', 'scripts/desktop.cs',
    'references/Elizhng-MIT.txt', 'references/sdt.md', 'references/workflow.md',
    *('scripts/' + name + '.py' for name in SCRIPTS),
    *('scripts/sdt_core/' + name for name in CORE),
)


def public_files():
    for name in PUBLIC:
        source = ROOT / name
        if ROOT not in source.resolve().parents:
            raise ValueError('资源路径超出 Skill 目录。')
        data = profiles.ordinary(source).read_bytes()
        if not data or publish.SECRETS.search(data):
            raise ValueError('发现空文件或疑似凭据。')
        yield name, data


def package(path):
    """A redistributable archive. Does not inspect *any* profile."""
    profiles.standard()
    data = tuple(public_files())
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as archive:
        for name, content in data:
            archive.writestr('personal-handwriting/' + name, content)
    return {'archive': str(path), 'files': len(data), 'sha256': profiles.digest(path.read_bytes())}


def bundle(profile, out, *, allow_partial=False):
    bank = profiles.read(profile)
    if not bank.summary()['complete'] and not (allow_partial and bank.direct):
        raise ValueError('完整部署需要 6763 个模型汉字和 310 个混排字符。'
                         '已核对的亲笔小字库可用 --allow-partial 单独预演。')
    # Repack masks from decoded pixels. No extraneous user fields, raw input, or metadata.
    reviewed = profiles.Bank(profiles.checked(bank.direct, clean=True), bank.generated,
                             profiles.checked(bank.extra, clean=True), bank.pressure,
                             profiles.checked(bank.words, clean=True), bank.trained)
    out.mkdir(parents=True, exist_ok=False)
    path = out / publish.PREFIX
    for name, data in public_files():
        file = path / name
        file.parent.mkdir(exist_ok=True, parents=True)
        with file.open('xb') as stream:
            stream.write(data)
    profiles.save(reviewed, path / 'profile')
    return path


def deploy(profile, repo, *, create=False, apply=False, confirm=None, allow_partial=False):
    if apply and not confirm:
        raise ValueError('请先预演并取得授权，再用 --confirm 指定预演摘要。')
    with tempfile.TemporaryDirectory(prefix='ink-release-') as tmp:
        dest = Path(tmp) / 'snapshot'
        folder = bundle(profile, dest, allow_partial=allow_partial)
        summary = profiles.read(folder / 'profile').summary()
        plan = publish.publish(dest, repo)
        mode = {'create_only': create, 'allow_partial': allow_partial, 'profile': summary}
        stamp = profiles.digest(profiles.encode({**mode, 'repo':repo, 'files':plan['files']}))
        if not apply:
            return {**plan, **mode, 'confirm':stamp}
        if confirm != stamp:
            raise ValueError('仓库、字库或程序与预演内容不符，请重新预演。')
        return {**publish.publish(dest, repo, create=create, apply=True), **mode}

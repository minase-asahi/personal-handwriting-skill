"""Build isolated release trees from an explicit allowlist, never from a user's whole directory."""
from pathlib import Path
import tempfile
import zipfile
import profiles
import publish

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ('capture', 'generate_sdt', 'handwriting', 'ingest', 'mixed', 'photo_ops', 'profiles',
           'publish', 'release', 'render', 'sdt', 'typeset')
CORE = ('__init__.py', 'encoder.py', 'gmm.py', 'model.py', 'transformer.py', 'LICENSE')
PUBLIC = (
    'SKILL.md', 'LICENSE', 'agents/openai.yaml', 'requirements.txt', 'assets/base.json.gz',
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


def bundle(profile, out):
    bank = profiles.read(profile)
    if not bank.summary()['complete']:
        raise ValueError('试写字库只用于本地预览，完整部署需要 6763 个汉字和 310 个混排字符。')
    # Repack masks from decoded pixels. No extraneous user fields, raw input, or metadata.
    reviewed = profiles.Bank(profiles.checked(bank.direct, clean=True), bank.generated,
                             profiles.checked(bank.extra, clean=True))
    out.mkdir(parents=True, exist_ok=False)
    path = out / publish.PREFIX
    for name, data in public_files():
        file = path / name
        file.parent.mkdir(exist_ok=True, parents=True)
        with file.open('xb') as stream:
            stream.write(data)
    profiles.save(reviewed, path / 'profile')
    return path


def deploy(profile, repo, *, create=False, apply=False, confirm=None):
    if apply and not confirm:
        raise ValueError('请先预演并取得授权，再用 --confirm 指定预演摘要。')
    with tempfile.TemporaryDirectory(prefix='ink-release-') as tmp:
        dest = Path(tmp) / 'snapshot'
        bundle(profile, dest)
        plan = publish.publish(dest, repo)
        stamp = profiles.digest(profiles.encode({'create':create, 'repo':repo, 'files':plan['files']}))
        if not apply:
            return {**plan, 'create_only':create, 'confirm':stamp}
        if confirm != stamp:
            raise ValueError('仓库、字库或程序与预演内容不符，请重新预演。')
        return publish.publish(dest, repo, create=create, apply=True)

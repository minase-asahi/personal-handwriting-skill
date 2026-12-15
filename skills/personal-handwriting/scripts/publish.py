"""Publish a validated, isolated skill snapshot to one personal private GitHub repo."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time


PREFIX = ".agents/skills/personal-handwriting/"
MAX_BYTES = 18 * 1024 * 1024
OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}"
ALLOWED = re.compile(
    r"SKILL\.md|LICENSE|agents/openai\.yaml|requirements\.txt|assets/base\.json\.gz"
    r"|scripts/[a-zA-Z_][a-zA-Z0-9_]*\.py"
    r"|scripts/desktop\.cs"
    r"|scripts/sdt_core/(?:(?:__init__|model|encoder|gmm|transformer)\.py|LICENSE)"
    r"|references/[a-zA-Z0-9_-]+\.(?:md|txt)"
    r"|profile/(?:manifest\.json|ink\.json|(?:mixed|sdt|pressure|words)\.json\.gz)"
)
REQUIRED = {"SKILL.md", "profile/manifest.json"}
DIRECTORIES = {
    ".agents", ".agents/skills", PREFIX[:-1],
    *(PREFIX + p for p in ("scripts", "scripts/sdt_core", "assets", "agents", "references", "profile")),
}
SECRETS = re.compile(
    rb"gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{38,}"
    rb"|-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|sk-(?:proj-)?[A-Za-z0-9_-]{40,}"
    rb"|https?://[^/\s:]+:[^/\s]+@"
)
MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}
"""


class EmptyRemote(ValueError):
    """GitHub confirmed this target has no initial commit."""


class NotReady(ValueError):
    """A read failed with HTTP 404, potentially during GitHub auto-initialization."""


def _ordinary(path):
    meta = path.lstat()
    if path.is_symlink() or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("部署目录不能包含链接或目录联接。")
    return meta


def _read(path, key, budget):
    meta = _ordinary(path)
    if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or not key.startswith(PREFIX)
            or not ALLOWED.fullmatch(key[len(PREFIX):]) or meta.st_size > budget):
        raise ValueError("部署文件超出允许范围，或包超过 18 MiB。")
    with path.open("rb") as stream:
        content = stream.read(budget + 1)
    if len(content) != meta.st_size or SECRETS.search(content):
        raise ValueError("文件发生变化或发现疑似凭据，已停止部署。")
    return content


def _snapshot(bundle):
    if not stat.S_ISDIR(_ordinary(bundle).st_mode):
        raise ValueError("请选择独立的部署目录。")
    files = {}
    budget = MAX_BYTES
    pending = [bundle]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            key = path.relative_to(bundle).as_posix()
            if stat.S_ISDIR(_ordinary(path).st_mode):
                if key not in DIRECTORIES:
                    raise ValueError("部署目录中有未授权的子目录。")
                pending.append(path)
                continue
            if len(files) >= 160 or key.lower() in {file.lower() for file in files}:
                raise ValueError("部署文件数量或名称冲突。")
            files[key] = _read(path, key, budget)
            budget -= len(files[key])
    if any(not files.get(PREFIX + key) for key in REQUIRED):
        raise ValueError("缺少 Skill 或个人字库清单。")
    return files


def _gh_executable():
    # Do not use shell lookup, PATHEXT or Windows' implicit current directory.
    cwd = Path.cwd().resolve()
    name = "gh.exe" if os.name == "nt" else "gh"
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(raw.strip('"'))
        if not folder.is_absolute() or (os.name == "nt" and str(folder).startswith("\\\\")):
            continue
        try:
            real = folder.resolve(strict=True)
            if real == cwd:
                continue
            cli = (real / name).resolve(strict=True)
            if cli.parent != cwd and cli.name.lower() == name and cli.is_file() and os.access(cli, os.X_OK):
                return str(cli)
        except (OSError, RuntimeError):
            continue
    raise ValueError("请将 GitHub CLI 所在的可信绝对目录加入 PATH。")


def _api(path, *, method="GET", data=None, missing=False):
    args = [_gh_executable(), "api", "--hostname", "github.com", "--include", "--method", method, path]
    body = None
    if data is not None:
        args += ["--input", "-"]
        body = json.dumps(data, separators=(",", ":")).encode()
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    for option in ("GH_DEBUG", "GH_FORCE_TTY"):
        env.pop(option, None)
    try:
        result = subprocess.run(args, input=body, capture_output=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("请检查 GitHub CLI、登录状态和网络，超时后先确认远端结果。") from None
    headers, _, raw = result.stdout.replace(b"\r\n", b"\n").partition(b"\n\n")
    status = re.match(rb"HTTP/\S+\s+([0-9]{3})\b", headers)
    code = int(status[1]) if status else 0
    if missing and code == 404:
        return None
    if method == "GET" and code == 404:
        raise NotReady("GitHub 未找到仓库或版本，请检查权限与初始化状态。")
    if code == 409 and "/git/ref/heads/" in path and b"git repository is empty" in raw.lower():
        raise EmptyRemote("目标仓库尚无首个提交。")
    if result.returncode or not 200 <= code < 300:
        raise ValueError(f"GitHub 请求未成功（HTTP {code}），请检查登录、权限、远端版本与网络。")
    try:
        response = json.loads(raw)
    except ValueError:
        raise ValueError("GitHub 响应格式异常。") from None
    if not isinstance(response, dict) or response.get("errors"):
        raise ValueError("GitHub 未确认操作，请检查权限与目标分支。")
    return response


def _verify(meta, repo, user, expected_id=None):
    owner = meta.get("owner")
    if (not isinstance(owner, dict) or meta.get("private") is not True or meta.get("visibility") != "private"
            or meta.get("fork") is not False or meta.get("archived") is not False
            or meta.get("full_name") != repo or not meta.get("id")
            or (expected_id is not None and expected_id != meta["id"])
            or owner.get("type") != "User" or owner.get("id") != user["id"]
            or owner.get("login") != user["login"]):
        raise ValueError("仓库身份或可见性异常，仅支持本人私有且非 Fork 的仓库。")
    branch = meta.get("default_branch", "")
    if not isinstance(branch, str) or not re.fullmatch(NAME, branch) or ".." in branch:
        raise ValueError("默认分支名称不受支持。")
    return branch


def _target(repo, create):
    user = _api("user")
    owner, name = repo.split("/")
    if user.get("type") != "User" or not user.get("id") or user.get("login") != owner:
        raise ValueError("仓库所有者必须与当前 GitHub 个人账号完全一致。")
    meta = _api("repos/" + repo, missing=True)
    created = meta is None
    if create and not created:
        raise ValueError("目标仓库已存在，创建操作不会修改它。更新现有仓库请单独授权。")
    if created:
        if not create:
            raise ValueError("仓库不存在或无法访问，新建私有仓库需要明确授权。")
        meta = _api("user/repos", method="POST", data={"name": name, "private": True, "auto_init": True})
    branch = _verify(meta, repo, user)
    return user, meta["id"], branch, created


def _oid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("GitHub 未返回有效版本号。")
    return value


def _linked_sha(response, field):
    link = response.get(field)
    return _oid(link.get("sha") if isinstance(link, dict) else None)


def _state(repo, user, repo_id, branch):
    base = "repos/" + repo
    current = _verify(_api(base), repo, user, repo_id)
    if branch != current:
        raise ValueError("默认分支发生变化，请重新检查。")
    ref = _api(base + "/git/ref/heads/" + branch)
    head = _linked_sha(ref, "object")
    commit = _api(base + "/git/commits/" + head)
    tree = _linked_sha(commit, "tree")
    result = _api(base + "/git/trees/" + tree + "?recursive=1")
    if result.get("truncated") is not False or not isinstance(result.get("tree"), list):
        raise ValueError("远端文件树不完整，无法核验。")
    return head, _existing(result["tree"])


def _existing(tree):
    result = {}
    for entry in tree:
        key = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not key:
            raise ValueError("远端文件树缺少有效路径，无法核验。")
        if key.lower() in DIRECTORIES:
            if key not in DIRECTORIES or entry.get("type") != "tree" or entry.get("mode") != "040000":
                raise ValueError("远端 Skill 路径冲突。")
            _oid(entry.get("sha"))
        elif key.lower().startswith(PREFIX):
            if not key.startswith(PREFIX) or entry.get("type") != "blob" or entry.get("mode") != "100644":
                raise ValueError("远端存在异常文件类型。")
            result[key] = _oid(entry.get("sha"))
    return result


def _commit(repo, branch, head, files):
    request = {
        "branch": {"repositoryNameWithOwner": repo, "branchName": branch},
        "expectedHeadOid": head,
        "message": {"headline": "feat: publish personal handwriting skill and verified glyphs"},
        "fileChanges": {"additions": [
            {"path": key, "contents": base64.b64encode(content).decode("ascii")}
            for key, content in sorted(files.items())
        ]},
    }
    response = _api("graphql", method="POST", data={"query": MUTATION, "variables": {"input": request}})
    if response.get("errors"):
        raise ValueError("写入失败，请先核验远端版本，不会强制推送。")
    try:
        oid = response["data"]["createCommitOnBranch"]["commit"]["oid"]
    except (KeyError, TypeError):
        raise ValueError("GitHub 未确认提交，请先核对远端版本。") from None
    return _oid(oid)


def _git_hash(data):
    # GitHub's Git blob object IDs use SHA-1. The deployment report uses SHA-256.
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def _wait_for_init(repo, user, repo_id, branch):
    # GitHub may return 404/409 while its initial README commit propagates.
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        try:
            return _state(repo, user, repo_id, branch)
        except (NotReady, EmptyRemote):
            continue
    raise ValueError("私有仓库已创建，初始化尚未确认。请稍后检查仓库，再以更新模式部署。")


def _initial_state(repo, user, repo_id, branch, files):
    try:
        return _state(repo, user, repo_id, branch)
    except EmptyRemote:
        # GitHub requires an initial commit before createCommitOnBranch is available.
        meta = _api("repos/" + repo)
        if _verify(meta, repo, user, repo_id) != branch or meta.get("size") != 0:
            raise ValueError("无法确认目标为空仓库。") from None
    key = PREFIX + "SKILL.md"
    request = {"message": "feat: initialize private handwriting skill",
               "content": base64.b64encode(files[key]).decode("ascii")}
    result = _api(f"repos/{repo}/contents/{key}", method="PUT", data=request)
    first = _linked_sha(result, "commit")
    head, old = _state(repo, user, repo_id, branch)
    if first != head or old != {key: _git_hash(files[key])}:
        raise ValueError("首个提交核验失败，已停止。")
    return head, old


def _protect_full_bank(repo, old, files):
    """A partial update must not downgrade an existing complete installation."""
    key = PREFIX + 'profile/manifest.json'
    if key not in old or json.loads(files[key])['summary']['complete']:
        return
    blob = _api(f'repos/{repo}/git/blobs/{old[key]}')
    try:
        if blob.get('encoding') != 'base64' or len(blob['content']) > 8192:
            raise ValueError
        raw = base64.b64decode(''.join(blob['content'].split()), validate=True)
        if _git_hash(raw) != old[key] or json.loads(raw)['summary']['complete'] is not False:
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError('远端有完整字库或无法核对版本，请为小字库使用单独的私有仓库。') from exc


def publish(bundle: Path, repo: str, *, apply=False, create=False) -> dict:
    """Default is fully offline. Pass a fresh validated snapshot from the skill packager."""
    if (not isinstance(repo, str) or not re.fullmatch(OWNER + "/" + NAME, repo)
            or ".." in repo or repo.endswith(".") or repo.lower().endswith(".git")
            or type(apply) is not bool or type(create) is not bool):
        raise ValueError("请提供准确的 GitHub 个人账号/仓库名。")
    files = _snapshot(Path(bundle))
    report = {"repo": repo, "files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
              "applied": False, "created": False, "sha": None}
    if not apply:
        return report
    user, repo_id, branch, created = _target(repo, create)
    if created:
        head, old = _wait_for_init(repo, user, repo_id, branch)
    else:
        head, old = _initial_state(repo, user, repo_id, branch, files)
    expected = {key: _git_hash(value) for key, value in files.items()}
    initialized = old == {PREFIX + "SKILL.md": expected[PREFIX + "SKILL.md"]}
    if old and not initialized and (old.keys() - files.keys() or any(PREFIX + key not in old for key in REQUIRED)):
        raise ValueError("远端 Skill 目录有额外文件或缺少清单，已停止以免覆盖。")
    changes = {k: v for k, v in files.items() if old.get(k) != expected[k]}
    if changes:
        _protect_full_bank(repo, old, files)
        head = _commit(repo, branch, head, changes)
        actual, hashes = _state(repo, user, repo_id, branch)
        if head != actual or hashes != expected:
            raise ValueError("提交后远端版本或字形文件校验不符，请检查仓库。")
    return {**report, "applied": True, "created": created, "sha": head,
            "branch": branch, "changed": len(changes), "url": "https://github.com/" + repo}

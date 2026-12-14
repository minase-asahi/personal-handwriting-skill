"""Fetch only pinned public SDT resources. No credentials or handwriting required."""
from hashlib import sha256
from http.client import HTTPException
import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

from runtime import CHECKPOINT, LIMITS

# Keep these URLs fixed. Never accept a digest from the server serving the file.
RELEASE = "https://github.com/minase-asahi/personal-handwriting-skill/releases/download/sdt-zh-v1"
SOURCE = "https://drive.usercontent.google.com/download?id={}&export=download&confirm=t"
WEIGHTS = SOURCE.format("1OAjW463bVgreCuDKT_aT8a94Cx-53ZKu")
ARCHIVE = SOURCE.format("1-1XO8Mluy0Z9DVCpviWUPKfqZsHJ4f7z")
WEIGHT_SIZE = 273_587_031
TEMPLATE_SIZE = 27_982_462
ARCHIVE_SIZE = 6_077_630_871
TEMPLATE = "Chinese_content.pkl"
BLOCK = 8 << 20


def cache_root():
    return Path.home() / ".personal-handwriting" / "runtime"


def _binary(reply):
    if "text/html" in reply.headers.get("Content-Type", "").lower():
        page = reply.read(4096).lower()
        if b"quota exceeded" in page or b"downloadquotaexceeded" in page:
            raise ValueError("SDT 官方下载配额暂时用尽，稍后重试可续传，或使用作者的百度网盘镜像和 prepare。")
        raise ValueError("上游返回了网页，未写入模型。请检查网络或使用官方离线文件。")


def _range(url, start, end, total):
    """end is exclusive. Never read the body if a server ignored Range."""
    if not 0 <= start < end <= total or end-start > BLOCK:
        raise ValueError("无效的模型分段。")
    last = f"bytes {start}-{end-1}/{total}"
    req = Request(url, headers={"Range": f"bytes={start}-{end-1}", "Accept-Encoding": "identity"})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=75) as reply:
                _binary(reply)
                if reply.status != 206 or reply.headers.get("Content-Range") != last:
                    raise OSError(f"上游未返回预期的数据段（HTTP {reply.status}）。")
                block = reply.read(end-start+1)
                if len(block) != end-start:
                    raise OSError("下载长度不符")
                return block
        except (HTTPException, OSError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if attempt == 2:
                raise ValueError(f"无法读取 SDT 官方分段，检查网络或配额后重试。{str(exc)[:100]}") from exc
            time.sleep(2**attempt)


class _Archive(io.RawIOBase):
    """Bounded, seekable remote ZIP64. zipfile requests only index and one member."""
    def __init__(self):
        self.pos = self.start = 0
        self.data = b""
        self.transferred = 0

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=os.SEEK_SET):
        pos = (0, self.pos, ARCHIVE_SIZE)[whence] + offset
        if not 0 <= pos <= ARCHIVE_SIZE:
            raise ValueError("模型压缩包偏移量有误。")
        self.pos = pos
        return pos

    def read(self, n=-1):
        end = ARCHIVE_SIZE if n < 0 else min(ARCHIVE_SIZE, self.pos+n)
        if end-self.pos > 32 << 20:
            raise ValueError("模型压缩包目录或成员过大。")
        out = bytearray()
        while self.pos < end:
            if not self.start <= self.pos < self.start + len(self.data):
                # Prefetch the end record, ZIP64 locator and central directory together.
                self.start = min(self.pos, max(0, ARCHIVE_SIZE-65536))
                stop = min(ARCHIVE_SIZE, self.start + min(BLOCK, max(65536, end-self.start)))
                self.transferred += stop-self.start
                if self.transferred > 64 << 20:
                    raise ValueError("模板获取超过 64 MiB 上限。")
                self.data = _range(ARCHIVE, self.start, stop, ARCHIVE_SIZE)
            offset = self.pos-self.start
            piece = self.data[offset:offset+end-self.pos]
            out.extend(piece)
            self.pos += len(piece)
        return bytes(out)


def _template():
    try:
        with _Archive() as remote, ZipFile(remote) as archive:
            matches = [item for item in archive.infolist()
                       if item.filename.rsplit("/", 1)[-1] == TEMPLATE]
            if len(matches) != 1:
                raise ValueError("中文模板成员缺失或不唯一。")
            item = matches[0]
            limit = LIMITS[TEMPLATE][1]
            if not (0 < item.file_size <= limit and 0 < item.compress_size <= limit):
                raise ValueError("中文模板大小异常。")
            # Never extract arbitrary paths or deserialize remote pickle objects.
            with archive.open(item) as stream:
                raw = stream.read(limit+1)
            if len(raw) != item.file_size:
                raise ValueError("中文模板长度无效。")
            return raw, remote.transferred
    except (BadZipFile, EOFError, NotImplementedError) as exc:
        raise ValueError("中文模板压缩包无效。") from exc


def _get_template():
    """Prefer the standalone file. The upstream archive is only a fallback."""
    try:
        req = Request(f"{RELEASE}/{TEMPLATE}", headers={"Accept-Encoding": "identity"})
        with urlopen(req, timeout=40) as reply:
            _binary(reply)
            if reply.status != 200:
                raise ValueError("GitHub 模板响应异常。")
            raw = reply.read(TEMPLATE_SIZE + 1)
            if len(raw) != TEMPLATE_SIZE or sha256(raw).hexdigest() != LIMITS[TEMPLATE][0]:
                raise ValueError("GitHub 模板校验失败。")
            return raw, len(raw), 'github'
    except (HTTPException, OSError, ValueError) as exc:
        if isinstance(exc, HTTPError):
            exc.close()
        print("SDT: GitHub 模板暂不可用，改从官方压缩包提取。", file=sys.stderr)
        raw, transferred = _template()
        return raw, transferred, 'upstream'


def _ordinary(path, directory=False):
    info = path.lstat()
    good = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not good or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("模型缓存不能是链接或特殊文件。")


def _verify(path, name):
    _ordinary(path)
    expected, limit = LIMITS[name]
    with path.open('rb') as f:
        if path.stat().st_size > limit or _digest(f) != expected:
            raise ValueError(f"{name} 校验失败，已拒绝加载。")


def _digest(stream):
    result = sha256()
    for chunk in iter(lambda: stream.read(1 << 20), b''):
        result.update(chunk)
    return result.hexdigest()


def _stream(part, offset, url):
    # A single request for the weights. Drive counts separate range requests
    # against the same download quota. Resume only after an interrupted transfer.
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    with urlopen(Request(url, headers=headers), timeout=60) as reply:
        _binary(reply)
        if reply.status == 200:
            offset = 0
        elif (reply.status != 206 or reply.headers.get("Content-Range") !=
              f"bytes {offset}-{WEIGHT_SIZE-1}/{WEIGHT_SIZE}"):
            raise OSError("权重返回范围有误。")
        size = reply.headers.get("Content-Length")
        if size is not None and size != str(WEIGHT_SIZE-offset):
            raise OSError("权重长度有误。")
        with part.open("ab" if offset else "wb") as out:
            while out.tell() < WEIGHT_SIZE:
                data = reply.read(min(1 << 20, WEIGHT_SIZE-out.tell()))
                if not data:
                    raise OSError("权重下载中断。")
                out.write(data)
                if out.tell() // BLOCK != (out.tell()-len(data)) // BLOCK:
                    print(f"SDT: {out.tell()}/{WEIGHT_SIZE} bytes", file=sys.stderr, flush=True)
            if reply.read(1):
                raise ValueError("上游权重超出预期大小。")
    return WEIGHT_SIZE-offset


def _checkpoint(path):
    part = path.with_suffix(".pth.part")
    received = 0
    github = f"{RELEASE}/{CHECKPOINT}"
    # A released file and the upstream checkpoint must be byte-for-byte identical.
    # Resume across sources only with an exact Content-Range, then verify all bytes.
    sources = (github, WEIGHTS, github)
    for attempt, url in enumerate(sources):
        if part.exists() or part.is_symlink():
            _ordinary(part)
        offset = part.stat().st_size if part.exists() else 0
        try:
            if offset != WEIGHT_SIZE:
                received += _stream(part, offset if offset < WEIGHT_SIZE else 0, url)
        except (HTTPException, OSError, ValueError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if url == WEIGHTS and isinstance(exc, ValueError):
                raise
            if attempt == len(sources) - 1:
                raise ValueError("GitHub 和官方源均未下载完整权重。保留缓存，重试可续传，也可用 prepare 导入。") from exc
            if part.exists():
                received += max(0, part.stat().st_size-offset)
            print("SDT: 权重下载中断，切换到" + ("官方源。" if url == github else "GitHub。"), file=sys.stderr)
            continue
        try:
            _verify(part, CHECKPOINT)
        except ValueError:
            part.unlink(missing_ok=True)
            if attempt == 0:
                print("SDT: 权重校验失败，丢弃临时文件并从官方源重新下载。", file=sys.stderr)
                continue
            raise
        os.replace(part, path)
        source = 'cache' if offset == WEIGHT_SIZE else ('github' if url == github else 'upstream')
        return received, source


def fetch(root):
    """Cache only verified files, publish atomically and reuse offline."""
    folder = root / "model"
    for parent in (root, folder):
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _ordinary(parent, directory=True)
    template = 'templates.npz' if (folder / 'templates.npz').exists() else TEMPLATE
    report = {'runtime': str(root.resolve()), 'downloaded_bytes': 0, 'cached': [], 'verified': [], 'sources': {}}
    for name in (template, CHECKPOINT):
        path = folder / name
        if path.exists() or path.is_symlink():
            _verify(path, name)
            report['cached'].append(name)
            source = 'cache'
        elif name == CHECKPOINT:
            transferred, source = _checkpoint(path)
            report['downloaded_bytes'] += transferred
        else:
            data, transferred, source = _get_template()
            report['downloaded_bytes'] += transferred
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
                temp = Path(stream.name)
                try:
                    stream.write(data)
                except OSError:
                    stream.close()
                    temp.unlink(missing_ok=True)
                    raise
            try:
                _verify(temp, name)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        report['sources'][name] = source
        report['verified'].append(name)
    return report

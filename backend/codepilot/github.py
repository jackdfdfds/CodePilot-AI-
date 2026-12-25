"""Import a size-limited text snapshot of a public GitHub repository, with no git hooks."""

import io
import re
import stat
import tempfile
import time
import zipfile
from pathlib import Path

import httpx

from .catalog import Secrets, sensitive
from .schema import ServiceError
from .workspaces import MAX_FILE_BYTES, MAX_FILES, PRIVATE_DATA, blocked_entry, is_source

PUBLIC_REPO = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_-][A-Za-z0-9_.-]{0,99})/?")
MAX_ARCHIVE = 12 * 1024 * 1024
MAX_EXPANDED = 24 * 1024 * 1024


def text_files(buffer: io.BytesIO, key: Secrets):
    total = count = 0
    with zipfile.ZipFile(buffer) as archive:
        if len(archive.infolist()) > 20000:
            raise ServiceError("仓库条目过多，请改用本地文件夹。", 422)
        for entry in archive.infolist():
            if "\\" in entry.orig_filename or "\x00" in entry.orig_filename:
                continue
            parts = entry.filename.split("/")
            if entry.is_dir() or len(parts) < 2 or len(parts) > 35 or len(entry.filename) > 320:
                continue
            mode = entry.external_attr >> 16
            if (stat.S_IFMT(mode) and not stat.S_ISREG(mode)) or entry.file_size > MAX_FILE_BYTES:
                continue
            if any(blocked_entry(p) or Path(p).is_reserved() for p in parts[1:]):
                continue
            if not is_source(parts[-1]) or sensitive(entry.filename, key):
                continue
            total += entry.file_size
            count += 1
            if total > MAX_EXPANDED or count > MAX_FILES:
                raise ServiceError("可用源码超过导入上限，请改用本地文件夹。", 422)
            try:
                raw = archive.read(entry)
                text = raw.decode("utf-8-sig")
            except UnicodeError:
                continue
            if "\x00" in text or sensitive(text, key) or PRIVATE_DATA.search(text):
                continue
            yield parts[1:], raw


def import_snapshot(
    url: str, base: Path, key: Secrets, transport: httpx.BaseTransport | None = None
) -> tuple[Path, str]:
    match = PUBLIC_REPO.fullmatch(url.strip())
    if not match:
        raise ServiceError("请填写公开仓库地址，格式为 https://github.com/作者/仓库。", 422)
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    if blocked_entry(repo) or Path(repo).is_reserved():
        raise ServiceError("仓库名称不可用。", 422)
    try:
        buffer = io.BytesIO()
        start = time.monotonic()
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=15) as client:
            with client.stream(
                "GET",
                f"https://codeload.github.com/{owner}/{repo}/zip/HEAD",
                headers={"Accept-Encoding": "identity"},
            ) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(65536):
                    if buffer.tell() + len(chunk) > MAX_ARCHIVE or time.monotonic() - start > 45:
                        raise ServiceError("下载超过 12 MB 或已超时，请改用本地文件夹。", 422)
                    buffer.write(chunk)
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            root = Path(temp) / repo
            for parts, raw in text_files(buffer, key):
                target = root.joinpath(*parts)
                if not target.resolve().is_relative_to(root.resolve()):
                    raise ServiceError("仓库包含非法路径。", 422)
                target.parent.mkdir(exist_ok=True, parents=True)
                with target.open("xb") as writer:
                    writer.write(raw)
            if not root.exists():
                raise ServiceError("公开仓库内没有符合范围的 UTF-8 源码。", 422)
            dest = Path(tempfile.mkdtemp(dir=base)) / repo
            root.rename(dest)
        return dest.resolve(), f"https://github.com/{owner}/{repo}"
    except (OSError, ValueError, httpx.HTTPError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ServiceError(
            "无法导入。请确认地址为公开仓库且本机能连接 GitHub，或改用本地文件夹。", 422
        ) from exc

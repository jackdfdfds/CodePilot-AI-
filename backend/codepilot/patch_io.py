"""Review a frozen patch and publish it only after an explicit, versioned user decision."""

import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from .catalog import Secrets
from .patches import FileChange, Patch, identity, valid_path
from .progress import fingerprint, report
from .schema import Run, ServiceError
from .tools import TaskFailure
from .workspaces import MAX_FILE_BYTES, check_root, checked_bytes, source_text, stamp

BLOCKED = "文件路径、权限或内容已不可用，不能安全写入。"


def _parents(root: Path, rel: str, created: dict[str, tuple[int, int]] | None = None):
    parent = root
    for part in rel.split("/")[:-1]:
        parent = parent / part
        try:
            identity(parent)
        except FileNotFoundError:
            if created is None:
                return False
            parent.mkdir()
            created[parent.relative_to(root).as_posix()] = identity(parent)
    return True


def _current(root: Path, path: str, secrets: Secrets) -> tuple[str | None, int | None]:
    if not valid_path(path, secrets):
        raise TaskFailure(BLOCKED)
    if not _parents(root, path):
        return None, None
    try:
        info = (root / path).lstat()
    except FileNotFoundError:
        return None, None
    raw = checked_bytes(root, path, stamp(info), MAX_FILE_BYTES)
    source_text(raw, secrets)
    return raw.decode("utf-8"), stat.S_IMODE(info.st_mode)


def _check(
    root: Path, root_id: tuple[int, int], change: FileChange, reverse: bool, secrets: Secrets
) -> dict | None:
    """Missing, empty and unreadable files are intentionally distinct."""
    expected = change.after if reverse else change.before
    try:
        if identity(check_root(str(root))) != root_id:
            return {"reason": "项目目录已被替换，不能写入。"}
        if reverse and change.after is None and not _parents(root, change.path):
            return {"reason": "原文件的上级目录已移走或删除"}
        current, mode = _current(root, change.path, secrets)
        if expected != current:
            if current is None:
                reason = "文件已被移走或删除"
            elif expected is None:
                reason = "同名文件已存在"
            else:
                reason = "文件内容已变化"
            return {"reason": reason, "current": current}
        if mode is not None and mode != change.mode:
            return {"reason": "文件权限已变化"}
    except (TaskFailure, ServiceError, OSError, ValueError, RuntimeError):
        return {"reason": BLOCKED}
    return None


def review(run: Run, patch: Patch, root: Path, secrets: Secrets) -> dict:
    assert run.patch
    info = run.patch
    files = []
    for change in patch.files:
        conflict = None
        if info.status in {"pending", "applied"}:
            conflict = _check(root, patch.root_id, change, info.status == "applied", secrets)
        files.append({**change.model_dump(exclude={"mode"}), "kind": change.kind, "conflict": conflict})
    conflicts = {f["path"]: f["conflict"] for f in files if f["conflict"]}
    observation = report(
        "view_diff",
        ", ".join(sorted(f.path for f in patch.files)),
        patch.version or fingerprint({f.path: f.after for f in patch.files}),
        "data",
        f"{len(files)} 个文件，{len(conflicts)} 个冲突",
        (info.status, conflicts),
    )
    return {"run_id": run.id, "revision": run.revision, "patch": info, "files": files, "report": observation}


def _install(source: Path, target: Path):
    # Never overwrite a new file created by another editor in the meantime.
    if os.name == "nt":
        os.rename(source, target)
    else:
        os.link(source, target, follow_symlinks=False)
        source.unlink()


def _conflict(path: str, reason: str) -> ServiceError:
    return ServiceError(f"{path} · {reason.rstrip('。')}。请重新比较，未覆盖本地修改。")


@contextmanager
def _swap(root: Path, patch: Patch, change: FileChange, reverse: bool, secrets: Secrets) -> Iterator[None]:
    """Keep the actual old file until every file and the SQLite update have succeeded."""
    path = change.path
    target = root / path
    previous, desired = (change.after, change.before) if reverse else (change.before, change.after)
    staged = backup = None
    installed = False
    try:
        if desired is not None:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".codepilot-", delete=False) as stream:
                staged = Path(stream.name)
                stream.write(desired.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            staged.chmod(change.mode)
        conflict = _check(root, patch.root_id, change, reverse, secrets)
        if conflict:
            raise _conflict(path, conflict["reason"])
        if previous is not None:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".codepilot-", delete=False) as stream:
                parked = Path(stream.name)
            try:
                os.replace(target, parked)
            except OSError:
                parked.unlink(missing_ok=True)
                raise
            backup = parked
            # Validate the file actually moved, not just the one present at preflight.
            if (
                checked_bytes(root, parked.relative_to(root).as_posix(), None, MAX_FILE_BYTES)
                != previous.encode("utf-8")
                or stat.S_IMODE(parked.lstat().st_mode) != change.mode
            ):
                raise _conflict(path, "文件在写入前被修改")
        if staged:
            _install(staged, target)
            installed = True
        yield
    except BaseException:
        try:
            if installed:
                if _check(root, patch.root_id, change, not reverse, secrets):
                    raise OSError
                target.unlink()
            if backup:
                _install(backup, target)
        except OSError as exc:
            saved = f"原件保留在 {backup.relative_to(root).as_posix()}。" if backup else ""
            raise ServiceError(f"{path} 回滚时检测到其他改动，请检查文件。{saved}") from exc
        raise
    else:
        if backup:
            with suppress(OSError):
                backup.unlink()
    finally:
        if staged:
            with suppress(OSError):
                staged.unlink(missing_ok=True)


def _remove_empty(root: Path, created: dict[str, tuple[int, int]]):
    for rel, expected in sorted(created.items(), key=lambda pair: -pair[0].count("/")):
        path = root / rel
        with suppress(OSError, TaskFailure, RuntimeError):
            if _parents(root, rel) and identity(path) == expected:
                path.rmdir()  # Only empty directories created by this patch.


@contextmanager
def write_patch(patch: Patch, root: Path, reverse: bool, secrets: Secrets) -> Iterator[None]:
    # Preflight the whole batch before touching any of the requested files.
    for change in patch.files:
        conflict = _check(root, patch.root_id, change, reverse, secrets)
        if conflict:
            raise _conflict(change.path, conflict["reason"])
    created: dict[str, tuple[int, int]] = {}
    try:
        with ExitStack() as stack:
            for change in patch.files:
                if identity(root) != patch.root_id:
                    raise TaskFailure(BLOCKED)
                # Only an addition may create parents. Never silently recreate an
                # existing directory moved away between preflight and installation.
                if not _parents(
                    root, change.path, created if not reverse and change.before is None else None
                ):
                    raise _conflict(change.path, "上级目录已移走或删除")
                stack.enter_context(_swap(root, patch, change, reverse, secrets))
            for change in patch.files:
                conflict = _check(root, patch.root_id, change, not reverse, secrets)
                if conflict:
                    raise _conflict(change.path, conflict["reason"])
            if not reverse:
                patch.created_dirs = created
            yield
    except BaseException as exc:
        _remove_empty(root, created)
        if isinstance(exc, (OSError, TaskFailure)):
            raise ServiceError("文件正在使用或没有写入权限，本次操作已中止。请重新比较。") from exc
        raise
    if reverse:
        _remove_empty(root, patch.created_dirs)

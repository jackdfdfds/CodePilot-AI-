"""Endpoints for explicit, local user actions. These are never registered as model tools."""

import os
import subprocess
import sys
import threading
from pathlib import Path

import httpx
from fastapi import APIRouter, Response
from pydantic import Field

from .catalog import KEY_NAMES, sensitive
from .github import import_snapshot
from .schema import Data, OpenWorkspace, SearchMode, ServiceError, Workspace
from .tools import TaskFailure
from .workspaces import MAX_LINES, LocalProject, blocked_entry, check_root, checked_bytes, text_version

IMAGE_TYPES = {
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".webp": ("image/webp", b"RIFF"),
    ".gif": ("image/gif", b"GIF8"),
}
MAX_IMAGE_BYTES = 4 * 1024 * 1024


class Query(Data):
    mode: SearchMode = "exact"
    selected_files: list[str] = Field(default_factory=list, max_length=12)
    query: str = Field(min_length=2, max_length=80)


class Preview(Data):
    whole: bool = False
    version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    file: str = Field(min_length=1, max_length=360)
    start_line: int = Field(ge=1, le=999_000, default=1)


PICKER = """
import tkinter as tk
from tkinter import filedialog
w = tk.Tk()
w.withdraw()
w.attributes('-topmost', True)
print(filedialog.askdirectory(parent=w, title='CodePilot AI', mustexist=True))
w.destroy()
"""


def pick_directory() -> str:
    # Run Tk in its own main thread and process, without a model key, shell, or user-supplied code.
    try:
        selection = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-c", PICKER],
            env={k: v for k, v in os.environ.items() if k.upper() not in KEY_NAMES},
            capture_output=True,
            encoding="utf-8",
            timeout=120,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return selection.stdout.strip()
    except (subprocess.SubprocessError, OSError, UnicodeError) as exc:
        raise ServiceError("本机文件夹选择器无法打开，请直接粘贴项目的绝对路径。", 422) from exc


def workspace_routes(app, database: Path, source_transport: httpx.BaseTransport | None):
    router = APIRouter(prefix="/api/workspaces")
    picker_lock = threading.Lock()
    import_lock = threading.Lock()

    @router.get("")
    def workspaces() -> list[Workspace]:
        return app.state.store.workspaces()

    @router.post("/choose")
    def choose():
        if not picker_lock.acquire(blocking=False):
            raise ServiceError("已有文件夹选择器打开。")
        try:
            return {"path": pick_directory()}
        finally:
            picker_lock.release()

    @router.post("")
    def register(data: OpenWorkspace) -> Workspace:
        if sensitive(data.path, app.state.catalog.secrets):
            raise ServiceError("请勿提交包含凭证的路径。", 422)
        root = check_root(data.path)
        LocalProject(root, root.name, app.state.catalog.secrets)
        return app.state.store.register(root)

    @router.post("/github")
    def github(data: OpenWorkspace) -> Workspace:
        if sensitive(data.path, app.state.catalog.secrets):
            raise ServiceError("请勿提交包含凭证的地址。", 422)
        if not import_lock.acquire(blocking=False):
            raise ServiceError("请等待当前导入完成。")
        try:
            root, source = import_snapshot(
                data.path, database.parent / "imports", app.state.catalog.secrets, source_transport
            )
            return app.state.store.register(root, source=source)
        finally:
            import_lock.release()

    def project(workspace_id: str, selected=None, *, allow_empty=False) -> LocalProject:
        workspace, root = app.state.store.workspace(workspace_id)
        view = LocalProject(
            root, workspace.name, app.state.catalog.secrets, selected=selected, allow_empty=allow_empty
        )
        view.search_index = app.state.search_index
        return view

    @router.get("/{workspace_id}/files")
    def catalog(workspace_id: str):
        return project(workspace_id).catalog()

    @router.post("/{workspace_id}/search")
    def search(workspace_id: str, data: Query):
        if len(data.query.strip()) < 2 or sensitive(data.query, app.state.catalog.secrets):
            raise ServiceError("请输入至少两个字符的搜索词，请勿填写凭证。", 422)
        view = project(workspace_id, data.selected_files, allow_empty=data.mode == "smart")
        try:
            return view.search(view.plan("search_code", {"query": data.query, "mode": data.mode}))
        except TaskFailure as exc:
            raise ServiceError(str(exc), 422) from exc

    @router.get("/{workspace_id}/image")
    def image(workspace_id: str, file: str):
        # Limited to raster images for the local Markdown viewer. No URLs, SVGs or model tools.
        unavailable = ServiceError("项目图片不可用。", 404)
        if (
            len(file) > 360
            or any(
                blocked_entry(part)
                or (os.path.isreserved(part) if hasattr(os.path, "isreserved") else Path(part).is_reserved())
                for part in file.split("/")
            )
            or sensitive(file, app.state.catalog.secrets)
        ):
            raise unavailable
        kind = IMAGE_TYPES.get(Path(file).suffix.lower())
        if not kind:
            raise unavailable
        workspace, root = app.state.store.workspace(workspace_id)
        if workspace.kind != "local":
            raise unavailable
        try:
            data = checked_bytes(check_root(str(root)), file, None, MAX_IMAGE_BYTES)
        except (ServiceError, TaskFailure) as exc:
            raise unavailable from exc
        media, prefix = kind
        if not data.startswith(prefix) or (media == "image/webp" and data[8:12] != b"WEBP"):
            raise unavailable
        return Response(data, media_type=media, headers={"Cross-Origin-Resource-Policy": "same-origin"})

    @router.post("/{workspace_id}/preview")
    def preview(workspace_id: str, data: Preview):
        view = project(workspace_id)
        try:
            if data.file not in view.files:
                raise TaskFailure("未找到此文件，请刷新项目后重试。")
            if data.whole or data.version:
                doc = view.document(data.file)
                if data.version and text_version(doc["text"]) != data.version:
                    raise ServiceError("文件在检索后发生变化，请返回列表重新搜索。")
                if data.whole:
                    return doc
                return view._page(doc["text"], data.start_line, data.start_line + MAX_LINES - 1)
            op = view.plan("read_file", {"file": data.file, "start_line": data.start_line})
            return view.preview(op)
        except TaskFailure as exc:
            raise ServiceError(str(exc), 422) from exc

    return router

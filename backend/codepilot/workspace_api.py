"""Endpoints for explicit, local user actions. These are never registered as model tools."""

import os
import subprocess
import sys
import threading
from pathlib import Path

import httpx
from fastapi import APIRouter
from pydantic import Field

from . import PRACTICE_ID, PROJECT, ROOT
from .github import import_snapshot
from .providers import sensitive
from .schema import Data, OpenWorkspace, ServiceError, Workspace
from .tools import TaskFailure
from .workspaces import LocalProject, check_root


class Query(Data):
    query: str = Field(min_length=2, max_length=80)


class Preview(Data):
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
            env={k: v for k, v in os.environ.items() if k.upper() != "DEEPSEEK_API_KEY"},
            capture_output=True,
            encoding="utf-8",
            timeout=120,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return selection.stdout.strip()
    except (subprocess.SubprocessError, OSError, UnicodeError) as exc:
        raise ServiceError("本机文件夹选择器无法打开，请直接粘贴项目的绝对路径。", 422) from exc


def workspace_routes(app, secret: str, database: Path, source_transport: httpx.BaseTransport | None):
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
        if sensitive(data.path, secret):
            raise ServiceError("请勿提交包含凭证的路径。", 422)
        root = check_root(data.path)
        if root == (ROOT / PROJECT).resolve():
            return app.state.store.workspaces()[0]
        LocalProject(root, root.name, secret)
        return app.state.store.register(root)

    @router.post("/github")
    def github(data: OpenWorkspace) -> Workspace:
        if sensitive(data.path, secret):
            raise ServiceError("请勿提交包含凭证的地址。", 422)
        if not import_lock.acquire(blocking=False):
            raise ServiceError("请等待当前导入完成。")
        try:
            root, source = import_snapshot(data.path, database.parent / "imports", secret, source_transport)
            return app.state.store.register(root, source=source)
        finally:
            import_lock.release()

    def project(workspace_id: str) -> LocalProject:
        if workspace_id == PRACTICE_ID:
            raise ServiceError("内置练习请直接使用示例回放或新建任务。", 422)
        workspace, root = app.state.store.workspace(workspace_id)
        return LocalProject(root, workspace.name, secret)

    @router.get("/{workspace_id}/files")
    def catalog(workspace_id: str):
        return project(workspace_id).catalog()

    @router.post("/{workspace_id}/search")
    def search(workspace_id: str, data: Query):
        if len(data.query.strip()) < 2 or sensitive(data.query, secret):
            raise ServiceError("请输入至少两个字符的搜索词，请勿填写凭证。", 422)
        return project(workspace_id).find(data.query.strip())

    @router.post("/{workspace_id}/preview")
    def preview(workspace_id: str, data: Preview):
        view = project(workspace_id)
        try:
            op = view.plan("read_file", data.model_dump())
            return view.preview(op)
        except TaskFailure as exc:
            raise ServiceError(str(exc), 422) from exc

    return router

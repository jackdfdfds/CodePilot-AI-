"""One runner per local workbench. Publish only after state and event have committed."""

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from .schema import (
    ACTIVE,
    CreateRequest,
    Decision,
    Run,
    RunHead,
    ServiceError,
    Workspace,
    uid,
    utcnow,
)


class Stopped(Exception):
    """The user cancelled the task while the worker was busy."""


@contextmanager
def single_runner(path: Path) -> Iterator[None]:
    """Only a fresh owner may mark unfinished tasks interrupted during startup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # A separate SQLite lock file keeps the task DB readable. The OS releases it on exit.
    with closing(sqlite3.connect(path.with_name(path.name + ".lock"), timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("无法独占任务库，请检查是否已经启动 CodePilot。") from exc
        yield


def interrupt(run: Run, *, failure: str | None = None) -> None:
    run.status = "failed" if failure else "cancelled"
    run.error = failure
    run.exit_status = "Interrupted" if failure else "Cancelled"
    for step in run.rounds:
        for action in step.actions:
            if action.status in {"queued", "waiting", "approved"}:
                action.status = "skipped" if failure else "cancelled"


class Store:
    def __init__(self, path: Path, publish: Callable[[], None]):
        self.changed = threading.Condition()
        self._publish = publish
        self._closed = False
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS workspaces (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL,
                kind TEXT NOT NULL,
                root TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                request_id TEXT UNIQUE,
                status TEXT NOT NULL,
                head TEXT NOT NULL,
                document TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active
                ON runs((1)) WHERE status IN ('running', 'waiting');
            CREATE TABLE IF NOT EXISTS events (
                cursor INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(id),
                revision INTEGER NOT NULL,
                kind TEXT NOT NULL,
                action_id TEXT,
                at TEXT NOT NULL,
                UNIQUE (run_id, revision)
            );
        """)
        with self.changed:
            for row in self.db.execute(
                "SELECT document FROM runs WHERE status IN ('running','waiting')"
            ).fetchall():
                run = Run.model_validate_json(row[0])
                interrupt(run, failure="上次服务已退出，未完成的动作不会自动重试。请新建任务。")
                self._save(run, "run.interrupted")

    def _save(self, run: Run, kind: str, action_id: str | None = None, request_id: str | None = None):
        """Caller holds the condition lock. No database transaction spans user input or an API request."""
        run.revision += 1
        with self.db:
            self.db.execute(
                """
                INSERT INTO runs(id,request_id,status,head,document) VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status, head=excluded.head, document=excluded.document
                """,
                (run.id, request_id, run.status, run.head().model_dump_json(), run.model_dump_json()),
            )
            self.db.execute(
                "INSERT INTO events(run_id,revision,kind,action_id,at) VALUES(?,?,?,?,?)",
                (run.id, run.revision, kind, action_id, utcnow()),
            )
        self.changed.notify_all()
        self._publish()

    def workspaces(self) -> list[Workspace]:
        with self.changed:
            local = self.db.execute("SELECT id,name,path,kind FROM workspaces ORDER BY rowid DESC")
            return [Workspace(**dict(row)) for row in local]

    def register(self, root: Path, *, source: str | None = None) -> Workspace:
        import os

        key = os.path.normcase(str(root))
        with self.changed, self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO workspaces(id,name,path,kind,root) VALUES(?,?,?,?,?)",
                (uid(), root.name, source or str(root), "github" if source else "local", key),
            )
            row = self.db.execute("SELECT id,name,path,kind FROM workspaces WHERE root=?", (key,)).fetchone()
            return Workspace(**dict(row))

    def workspace(self, workspace_id: str) -> tuple[Workspace, Path]:
        with self.changed:
            row = self.db.execute("SELECT * FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        if not row:
            raise ServiceError("找不到该工作区，请重新打开项目。", 404)
        data = dict(row)
        root = Path(data.pop("root"))
        return Workspace(**data), root

    def bootstrap(self) -> dict:
        with self.changed:
            recent = [
                row[0]
                for row in self.db.execute(
                    "SELECT head FROM runs WHERE json_extract(head, '$.mode') IN ('deepseek','agent') ORDER BY rowid DESC"
                )
            ]
            cursor = self.db.execute("SELECT IFNULL(MAX(cursor),0) FROM events").fetchone()[0]
        return {
            "runs": [RunHead.model_validate_json(head) for head in recent],
            "cursor": cursor,
            "workspaces": self.workspaces(),
        }

    def events(self, after: int, run_id: str | None = None) -> list[dict]:
        with self.changed:
            data = self.db.execute(
                """SELECT e.* FROM events e JOIN runs r ON r.id=e.run_id
                   WHERE cursor>? AND (? IS NULL OR run_id=?) AND json_extract(r.head, '$.mode') IN ('deepseek','agent')
                   ORDER BY cursor LIMIT 200""",
                (after, run_id, run_id),
            )
            return [dict(row) for row in data]

    def get(self, run_id: str) -> Run:
        with self.changed:
            if self._closed:
                raise Stopped
            row = self.db.execute(
                "SELECT document FROM runs WHERE id=? AND json_extract(head, '$.mode') IN ('deepseek','agent')",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ServiceError("未找到这条任务记录。", 404)
            return Run.model_validate_json(row[0])

    def used_legacy_deepseek(self) -> bool:
        with self.changed:
            return bool(
                self.db.execute(
                    """SELECT 1 FROM runs WHERE json_extract(head, '$.mode')='deepseek'
                   AND status IN ('completed','incomplete') LIMIT 1"""
                ).fetchone()
            )

    def active(self) -> bool:
        with self.changed:
            return bool(
                self.db.execute("SELECT 1 FROM runs WHERE status IN ('running','waiting')").fetchone()
            )

    def create(self, req: CreateRequest, model: str, project: str) -> tuple[Run, bool]:
        with self.changed:
            previous = self.db.execute("SELECT id FROM runs WHERE request_id=?", (req.request_id,)).fetchone()
            if previous:
                run = self.get(previous[0])
                if (
                    run.goal != req.goal.strip()
                    or run.provider != req.provider
                    or run.model != model
                    or run.share_history != req.share_history
                    or run.workspace_id != req.workspace_id
                    or run.context != req.context
                    or run.max_calls != req.max_calls
                    or run.parent_id != req.parent_id
                    or run.allow_selected != req.allow_selected
                    or run.selected_files != req.selected_files
                ):
                    raise ServiceError("请求编号已用于另一项任务。")
                return run, False
            if self.active():
                raise ServiceError("已有任务在运行，请先处理或停止该任务。")
            goal = req.goal.strip()
            run = Run(
                title=" ".join(goal.split())[:48],
                goal=goal,
                model=model,
                project=project,
                workspace_id=req.workspace_id,
                context=req.context,
                max_calls=req.max_calls,
                selected_files=req.selected_files,
                parent_id=req.parent_id,
                allow_selected=req.allow_selected,
                mode="agent",
                provider=req.provider,
                share_history=req.share_history,
                status="running",
                created_at=utcnow(),
            )
            self._save(run, "run.created", request_id=req.request_id)
            return run, True

    @contextmanager
    def update(self, run_id: str, kind: str, action_id: str | None = None) -> Iterator[Run]:
        with self.changed:
            run = self.get(run_id)
            if run.status not in ACTIVE:
                raise Stopped
            yield run
            self._save(run, kind, action_id=action_id)

    def decide(self, run_id: str, action_id: str, decision: Decision) -> Run:
        if decision.allow_for_run and not decision.allow:
            raise ServiceError("拒绝操作时不能授予后续读取权限。", 422)
        with self.changed:
            run = self.get(run_id)
            op = next((a for step in run.rounds for a in step.actions if a.id == action_id), None)
            if op is None:
                raise ServiceError("该动作不属于本任务。", 404)
            if op.status != "waiting" or run.status != "waiting":
                # A delayed retry must never turn an earlier one-off approval into a grant.
                same_approval = action_id == run.read_grant_id if decision.allow_for_run else not op.scoped
                if decision.allow and same_approval and op.status in {"approved", "done", "failed"}:
                    return run
                if (
                    not decision.allow
                    and op.status == "rejected"
                    and op.feedback == decision.feedback.strip()
                ):
                    return run
                raise ServiceError("动作已处理或任务已停止，不能再次修改。")
            run.status = "running"
            op.status = "approved" if decision.allow else "rejected"
            op.feedback = None if decision.allow else decision.feedback.strip()
            if decision.allow_for_run:
                run.read_grant_id = action_id
                op.scoped = True
                self._save(run, "action.granted_for_run", action_id)
            else:
                self._save(run, "action." + op.status, action_id)
            return run

    def wait_for_decision(self, run_id: str) -> None:
        with self.changed:
            self.changed.wait_for(lambda: self._closed or self.get(run_id).status != "waiting")
            if self._closed:
                raise Stopped

    def cancel(self, run_id: str) -> Run:
        with self.changed:
            run = self.get(run_id)
            if run.status == "cancelled":
                return run
            if run.status not in ACTIVE:
                raise ServiceError("当前任务不能取消。")
            interrupt(run)
            self._save(run, "run.cancelled")
            return run

    def close(self):
        with self.changed:
            self._closed = True
            self.changed.notify_all()
            self.db.close()

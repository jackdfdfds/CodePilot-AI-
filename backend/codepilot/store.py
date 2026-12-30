"""One runner per local workbench. Publish only after state and event have committed."""

import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import NamedTuple

from .catalog import Secrets
from .citations import check_citations
from .patch_io import review, write_patch
from .patches import Patch, is_acceptance
from .progress import unsuccessful
from .schema import (
    ACTIVE,
    CreateRequest,
    Decision,
    PatchDecision,
    ProgressDecision,
    Run,
    RunHead,
    ServiceError,
    Verification,
    Workspace,
    uid,
    utcnow,
)
from .verification import CHANGED, stale, verify

UNDO_SECONDS = 12


class Stopped(Exception):
    """The user cancelled the task while the worker was busy."""


class LiveAnswer(NamedTuple):
    run_id: str
    revision: int
    text: str = ""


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
                if failure and action.status == "approved":
                    action.warning = failure
                    action.report = unsuccessful(action, run.snapshot_version)
                action.status = "skipped" if failure else "cancelled"


class Store:
    def __init__(self, path: Path, publish: Callable[[], None]):
        self.changed = threading.Condition()
        self._publish = publish
        self.history_version = 0
        self._closed = False
        self._verifying: str | None = None
        self._live: LiveAnswer | None = None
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
            CREATE TABLE IF NOT EXISTS patches (
                run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
                document TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                cursor INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(id),
                revision INTEGER NOT NULL,
                kind TEXT NOT NULL,
                action_id TEXT,
                at TEXT NOT NULL,
                UNIQUE (run_id, revision)
            );
            CREATE TABLE IF NOT EXISTS removed_turns (
                run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
                token TEXT NOT NULL,
                expires REAL NOT NULL
            );
            CREATE TEMP VIEW visible_runs AS
                SELECT rowid AS position, * FROM runs
                WHERE json_extract(head, '$.mode') IN ('deepseek','agent')
                AND id NOT IN (SELECT run_id FROM removed_turns);
        """)
        with self.changed:
            self.purge_removed()
            remaining = self.db.execute("SELECT MAX(expires) FROM removed_turns").fetchone()[0]
            if remaining:
                self._schedule_purge(remaining - time.time())
            for row in self.db.execute(
                "SELECT document FROM runs WHERE status IN ('running','waiting')"
            ).fetchall():
                run = Run.model_validate_json(row[0])
                interrupt(run, failure="上次服务已退出，未完成的动作不会自动重试。请新建任务。")
                self._save(run, "run.interrupted")
            for row in self.db.execute(
                """SELECT document FROM runs WHERE json_extract(document,'$.verification.status')='running'"""
            ).fetchall():
                run = Run.model_validate_json(row[0])
                run.verification.status = "unverified"
                run.verification.message = "验证期间服务退出，请重新验证。"
                self._save(run, "verification.interrupted")

    def _check_answer(self, run: Run, patch: Patch | None = None):
        if not run.answer or run.unverified_citations is not None:
            return
        # A legacy answer may have a saved patch but no citation metadata.
        # Project it using the original snapshots, without opening today's files.
        if run.patch and not patch:
            saved = self.db.execute("SELECT document FROM patches WHERE run_id=?", (run.id,)).fetchone()
            if saved:
                patch = Patch.model_validate_json(saved[0])
        run.answer, run.unverified_citations = check_citations(run.answer, run.rounds, patch)

    def _save(
        self,
        run: Run,
        kind: str,
        action_id: str | None = None,
        request_id: str | None = None,
        *,
        patch: Patch | None = None,
    ):
        """Caller holds the condition lock. No database transaction spans user input or an API request."""
        self._check_answer(run, patch)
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
            if patch:
                self.db.execute(
                    """INSERT INTO patches(run_id,document) VALUES (?,?)
                    ON CONFLICT(run_id) DO UPDATE SET document=excluded.document""",
                    (run.id, patch.model_dump_json()),
                )
            self.db.execute(
                "INSERT INTO events(run_id,revision,kind,action_id,at) VALUES(?,?,?,?,?)",
                (run.id, run.revision, kind, action_id, utcnow()),
            )
        # The database enforces one active task. Only the outstanding model
        # request may publish a draft, and its next committed event supersedes it.
        self._live = LiveAnswer(run.id, run.revision) if kind == "model.requested" else None
        self.changed.notify_all()
        try:
            self._publish()
        except RuntimeError:
            # The transaction already committed. A closing socket loop must
            # not roll back just the files and leave an applied record behind.
            logging.warning("Notification loop unavailable after saving %s", kind)

    def live_answer(self) -> LiveAnswer | None:
        with self.changed:
            return self._live

    def stream(self, run_id: str, delta: str | None):
        with self.changed:
            live = self._live
            if self._closed or not live or live.run_id != run_id:
                raise Stopped
            if delta == "" or (delta is None and not live.text):
                return
            self._live = live._replace(text="" if delta is None else live.text + delta)
            self._publish()

    def keep_interrupted_answer(self, run_id: str) -> bool:
        with self.changed:
            if not self._live or self._live.run_id != run_id or not self._live.text.strip():
                return False
            run = self.worker_run(run_id)
            run.answer = self._live.text.strip()
            run.status = "incomplete"
            run.exit_status = "Interrupted"
            run.rounds[-1].title = "生成回答时连接中断"
            self._save(run, "run.incomplete")
            return True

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

    def history(self) -> dict:
        with self.changed:
            heads = self.db.execute("SELECT head FROM visible_runs ORDER BY position DESC")
            return {
                "runs": [RunHead.model_validate_json(row[0]) for row in heads],
                "history_version": self.history_version,
            }

    def bootstrap(self) -> dict:
        with self.changed:
            # Deleting the newest conversation must not turn the event clock backwards.
            cursor = self.db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
            return {**self.history(), "cursor": cursor[0] if cursor else 0, "workspaces": self.workspaces()}

    def _history_changed(self) -> dict:
        self.history_version += 1
        self._publish()
        return self.history()

    def remove_conversation(self, leaf: str) -> dict:
        with self.changed:
            heads = {r.id: r for r in self.history()["runs"]}
            if leaf not in heads:
                raise ServiceError("这段对话已不存在。", 404)
            children = Counter(r.parent_id for r in heads.values())
            if children[leaf]:
                raise ServiceError("对话已有新消息，请从最近对话中删除。")
            turn = heads[leaf]
            ids = []
            # Walk up only the branch that disappears from the sidebar. Other leaves
            # still refer to their common ancestors, including the original question.
            while True:
                if turn.status in ACTIVE or self._verifying == turn.id:
                    raise ServiceError("请先停止正在进行的对话。")
                ids.append(turn.id)
                parent = heads.get(turn.parent_id)
                if not parent or children[parent.id] > 1 or parent.workspace_id != turn.workspace_id:
                    break
                turn = parent
            token = uid()
            until = time.time() + UNDO_SECONDS
            with self.db:
                self.db.executemany(
                    "INSERT INTO removed_turns(run_id, token, expires) VALUES (?, ?, ?)",
                    [(run_id, token, until) for run_id in ids],
                )
            self._schedule_purge(UNDO_SECONDS)
            return {**self._history_changed(), "token": token, "undo_seconds": UNDO_SECONDS}

    def restore_conversation(self, token: str, also: list[str] | None = None) -> dict:
        """Restore this tab's pending deletions in one transaction and one history update."""
        tokens = json.dumps([token, *(also or [])])
        with self.changed:
            with self.db:
                # Include any shared ancestors that were hidden by a later deletion.
                self.db.execute(
                    """WITH RECURSIVE branch(id) AS (
                        SELECT run_id FROM removed_turns
                        WHERE token IN (SELECT value FROM json_each(?)) AND expires>?
                        UNION
                        SELECT json_extract(r.head, '$.parent_id') FROM runs r JOIN branch b ON r.id=b.id
                    ) DELETE FROM removed_turns WHERE run_id IN (SELECT id FROM branch)""",
                    (tokens, time.time()),
                )
                if not self.db.execute("SELECT changes()").fetchone()[0]:
                    raise ServiceError("撤销时间已过或对话已恢复。", 410)
            return self._history_changed()

    def _schedule_purge(self, delay: float):
        timer = threading.Timer(max(0, delay) + 0.1, self.purge_removed)
        timer.daemon = True
        timer.start()

    def purge_removed(self):
        with self.changed:
            if self._closed:
                return
            now = time.time()
            with self.db:
                for table, column in (("events", "run_id"), ("runs", "id")):
                    self.db.execute(
                        f"DELETE FROM {table} WHERE {column} IN (SELECT run_id FROM removed_turns WHERE expires<=?)",
                        (now,),
                    )

    def events(self, after: int, run_id: str | None = None) -> list[dict]:
        with self.changed:
            data = self.db.execute(
                """SELECT e.* FROM events e JOIN visible_runs r ON r.id=e.run_id
                   WHERE cursor>? AND (? IS NULL OR run_id=?)
                   ORDER BY cursor LIMIT 200""",
                (after, run_id, run_id),
            )
            return [dict(row) for row in data]

    def get(self, run_id: str) -> Run:
        with self.changed:
            if self._closed:
                raise Stopped
            row = self.db.execute(
                "SELECT document FROM visible_runs WHERE id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ServiceError("未找到这条任务记录。", 404)
            run = Run.model_validate_json(row[0])
            self._check_answer(run)
            return run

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
            return self._verifying is not None or bool(
                self.db.execute("SELECT 1 FROM runs WHERE status IN ('running','waiting')").fetchone()
            )

    def create(self, req: CreateRequest, model: str, project: str) -> tuple[Run, bool]:
        with self.changed:
            previous = self.db.execute("SELECT id FROM runs WHERE request_id=?", (req.request_id,)).fetchone()
            if previous:
                run = self.get(previous[0])
                if (
                    run.goal != req.goal.strip()
                    or run.intent != req.intent
                    or run.provider != req.provider
                    or run.model != model
                    or run.share_history != req.share_history
                    or run.workspace_id != req.workspace_id
                    or run.context != req.context
                    or run.max_calls != req.max_calls
                    or run.parent_id != req.parent_id
                    or run.allow_selected != req.allow_selected
                    or run.allow_project != req.allow_project
                    or run.selected_files != req.selected_files
                ):
                    raise ServiceError("请求编号已用于另一项任务。")
                return run, False
            if req.parent_id:
                self.get(req.parent_id)  # A deletion can race prompt preparation.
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
                allow_project=req.allow_project,
                mode="agent",
                intent=req.intent,
                provider=req.provider,
                share_history=req.share_history,
                status="running",
                created_at=utcnow(),
            )
            self._save(run, "run.created", request_id=req.request_id)
            return run, True

    def worker_run(self, run_id: str) -> Run:
        """A cancelled task may already be hidden or purged by the time its worker resumes."""
        try:
            run = self.get(run_id)
        except ServiceError as error:
            raise Stopped from error
        if run.status not in ACTIVE:
            raise Stopped
        return run

    @contextmanager
    def update(
        self, run_id: str, kind: str, action_id: str | None = None, *, patch: Patch | None = None
    ) -> Iterator[Run]:
        with self.changed:
            run = self.worker_run(run_id)
            yield run
            self._save(run, kind, action_id=action_id, patch=patch)

    def _patch(self, run: Run) -> tuple[Patch, Path]:
        row = self.db.execute("SELECT document FROM patches WHERE run_id=?", (run.id,)).fetchone()
        if not row or not run.patch or run.intent not in ("edit", "auto") or run.status != "completed":
            raise ServiceError("这条任务没有可审查的变更。", 404)
        workspace, root = self.workspace(run.workspace_id)
        if workspace.kind != "local":
            raise ServiceError("仅可在本机项目审查变更。", 422)
        return Patch.model_validate_json(row[0]), root

    def review_patch(self, run_id: str, secrets: Secrets) -> dict:
        with self.changed:
            run = self.get(run_id)
            patch, root = self._patch(run)
        detail = review(run, patch, root, secrets)
        detail["can_verify"] = True
        detail["verification_stale"] = bool(
            run.patch.status == "pending"
            and run.verification
            and run.verification.status in {"passed", "failed"}
            and stale(run, patch, root, secrets)
        )
        return detail

    def verify_patch(self, run_id: str, revision: int, secrets: Secrets) -> Run:
        with self.changed:
            run = self.get(run_id)
            patch, root = self._patch(run)
            if run.revision != revision or run.patch.status != "pending":
                raise ServiceError("只能验证当前版本的待审查补丁，请重新比较。")
            if self.active():
                raise ServiceError("已有任务或验证在运行，请等待结束。")
            if any(f["conflict"] for f in review(run, patch, root, secrets)["files"]):
                raise ServiceError(CHANGED)
            run.verification = Verification()
            self._save(run, "verification.started")
            self._verifying = run.id
            worker = threading.Thread(
                target=self._verify,
                args=(run.model_copy(deep=True), patch, root, secrets),
                name=f"verify-{run.id[:8]}",
                daemon=True,
            )
            try:
                worker.start()
            except RuntimeError:
                self._verifying = None
                run.verification = Verification(status="unverified", message="无法启动验证任务。")
                self._save(run, "verification.interrupted")
            return run

    def _verify(self, run: Run, patch: Patch, root: Path, secrets: Secrets):
        # Never hold the database lock while Docker runs. Progress uses the regular
        # revision/event stream so a refresh or a second tab cannot start another check.
        def publish(result: Verification):
            with self.changed:
                if self._closed:
                    raise Stopped
                current = self.get(run.id)
                if self._verifying != run.id or current.revision != run.revision:
                    raise Stopped
                current.verification = result
                self._save(
                    current, "verification." + ("progress" if result.status == "running" else result.status)
                )
                run.revision = current.revision

        try:
            try:
                result = verify(run, patch, root, secrets, publish)
            except Stopped:
                return
            except Exception as exc:
                logging.error("Verification %s: %s", run.id, type(exc).__name__)
                result = Verification(status="unverified", message="验证未完成，请检查本机环境后重试。")
            try:
                publish(result)
            except sqlite3.Error:
                # If a transient commit failed, never advertise an unsaved pass.
                publish(Verification(status="unverified", message="保存验证结果失败，请重新验证。"))
        except Stopped:
            return
        except sqlite3.Error:
            logging.error("Could not persist verification for %s", run.id)
        finally:
            with self.changed:
                if self._verifying == run.id:
                    self._verifying = None

    def decide_patch(self, run_id: str, decision: PatchDecision, secrets: Secrets) -> Run:
        # Serialise approval with other tabs, task creation and conversation removal.
        with self.changed:
            run = self.get(run_id)
            patch, root = self._patch(run)
            assert run.patch
            old, new = {
                "apply": ("pending", "applied"),
                "discard": ("pending", "discarded"),
                "revert": ("applied", "reverted"),
            }[decision.action]
            if run.patch.status == new and run.revision == decision.revision + 1:
                return run
            if run.patch.status != old or decision.revision != run.revision:
                raise ServiceError("变更已处理或版本已更新，请重新比较。")
            if self.active():
                raise ServiceError("请等待当前任务结束再处理变更。")
            if decision.action == "apply" and any(is_acceptance(f.path) for f in patch.files):
                raise ServiceError("旧补丁包含独立验收目录，无法应用。请丢弃后重新生成。")
            if (
                decision.action == "apply"
                and run.verification
                and run.verification.status in {"passed", "failed"}
                and stale(run, patch, root, secrets)
            ):
                run.verification.status = "unverified"
                run.verification.message = CHANGED
                self._save(run, "verification.stale")
                raise ServiceError(CHANGED)
            run.patch.status = new
            run.patch.updated_at = utcnow()
            try:
                if decision.action == "discard":
                    self._save(run, "patch.discarded")
                else:
                    with write_patch(patch, root, decision.action == "revert", secrets):
                        self._save(run, "patch." + new, patch=patch)
            except sqlite3.Error as exc:
                raise ServiceError("无法保存变更记录，本次操作已取消。请检查磁盘空间并重新比较。") from exc
            return run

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
            if not decision.allow:
                op.report = unsuccessful(op, run.snapshot_version)
            if decision.allow_for_run:
                run.read_grant_id = action_id
                op.scoped = True
                self._save(run, "action.granted_for_run", action_id)
            else:
                self._save(run, "action." + op.status, action_id)
            return run

    def decide_progress(self, run_id: str, decision: ProgressDecision) -> Run:
        """Bind each choice to one specific pause, never to a file approval."""
        with self.changed:
            run = self.get(run_id)
            step = next((s for s in run.rounds if s.number == decision.round_number), None)
            if not step or not step.progress or step.progress.kind != "pause":
                raise ServiceError("当前没有这次暂停，请查看最新进度。")
            notice = step.progress
            if notice.choice == decision.choice:
                return run
            if notice.choice or run.status != "waiting" or step is not run.rounds[-1] or run.pending():
                raise ServiceError("这次暂停已处理或任务已停止。")
            left = run.max_calls - step.number
            if left <= 0 or (decision.choice == "continue" and left == 1 and run.intent == "ask"):
                raise ServiceError("剩余请求仅够直接回答，不能继续查找。")
            notice.choice = decision.choice
            run.status = "running"
            self._save(run, "progress.answered" if decision.choice == "answer" else "progress.continued")
            return run

    def wait_for_decision(self, run_id: str) -> None:
        with self.changed:
            self.changed.wait_for(lambda: self._closed or self.worker_run(run_id).status != "waiting")
            if self._closed:
                raise Stopped

    def cancel(self, run_id: str) -> Run:
        with self.changed:
            run = self.get(run_id)
            if run.status == "cancelled":
                return run
            if run.status not in ACTIVE:
                raise ServiceError("当前任务不能取消。")
            if self._live and self._live.run_id == run_id and self._live.text.strip():
                run.answer = self._live.text.strip()
                run.rounds[-1].title = "已停止生成回答"
            interrupt(run)
            self._save(run, "run.cancelled")
            return run

    def close(self):
        with self.changed:
            self._closed = True
            self._live = None
            self.changed.notify_all()
            self.db.close()

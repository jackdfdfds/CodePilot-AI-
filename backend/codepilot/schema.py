"""Stable browser-facing types shared by immutable traces and live tasks."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from . import CONTEXT_LIMIT, MAX_CALLS, REQUEST_LIMIT

Status = Literal["running", "waiting", "completed", "cancelled", "failed", "incomplete"]
Tool = Literal["list_files", "read_file", "search_code", "propose_patch"]
Intent = Literal["ask", "edit"]
PatchStatus = Literal["pending", "applied", "discarded", "reverted"]
ActionStatus = Literal["queued", "waiting", "approved", "done", "failed", "rejected", "cancelled", "skipped"]
ACTIVE = {"running", "waiting"}


def uid() -> str:
    return uuid4().hex


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ContextPolicy(Data):
    strategy: Literal["compact", "truncate", "full"] = "compact"
    window: int = Field(default=CONTEXT_LIMIT, ge=512, le=CONTEXT_LIMIT)
    threshold: int = Field(default=90, ge=20, le=95)
    keep_ratio: int = Field(default=50, ge=5, le=90)


class ContextStats(Data):
    before: int
    after: int
    effect: Literal["none", "compact", "truncate", "skipped"] = "none"
    removed_turns: int = 0
    detail: str = ""


class Workspace(Data):
    id: str
    name: str
    path: str
    kind: Literal["local", "github"] = "local"


class OpenWorkspace(Data):
    path: str = Field(min_length=1, max_length=1024)


class Action(Data):
    id: str = Field(default_factory=uid)
    tool: Tool
    scoped: bool = False
    label: str
    command: str
    file: str | None = None
    path: str | None = None
    query: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    status: ActionStatus = "queued"
    result: str | None = None
    returncode: int | None = None
    feedback: str | None = None
    warning: str | None = None


class Usage(Data):
    prompt: int = Field(ge=0)
    completion: int = Field(ge=0)


class Round(Data):
    number: int
    title: str
    note: str = ""
    warning: str | None = None
    usage: Usage | None = None
    actions: list[Action] = Field(default_factory=list)
    kind: Literal["analysis", "summary"] = "analysis"
    context: ContextStats | None = None
    summary: str | None = None


class PatchInfo(Data):
    status: PatchStatus = "pending"
    files: int
    additions: int
    deletions: int
    updated_at: str = Field(default_factory=utcnow)


class PatchDecision(Data):
    action: Literal["apply", "discard", "revert"]
    revision: int = Field(ge=1)


class RunHead(Data):
    id: str = Field(default_factory=uid)
    mode: str = "deepseek"
    provider: str = "deepseek"
    model: str = "deepseek-chat"  # Pre-catalog history never stored model on the head.
    parent_id: str | None = None
    title: str
    status: Status
    created_at: str | None = None
    revision: int = 0
    workspace_id: str = ""
    intent: Intent = "ask"
    patch: PatchInfo | None = None


class Run(RunHead):
    goal: str
    project: str = ""
    allow_selected: bool = False
    allow_project: bool = False
    # The waiting action where the user granted access for the rest of this question.
    # Keep allow_selected immutable so creation retries retain their original meaning.
    read_grant_id: str | None = None
    share_history: bool = False
    rounds: list[Round] = Field(default_factory=list)
    answer: str | None = None
    error: str | None = None
    exit_status: str | None = None
    context: ContextPolicy | None = None
    max_calls: int = MAX_CALLS
    selected_files: list[str] = Field(default_factory=list)

    def head(self) -> RunHead:
        return RunHead(**{key: getattr(self, key) for key in RunHead.model_fields})

    def pending(self) -> Action | None:
        if not self.rounds:
            return None
        return next((op for op in self.rounds[-1].actions if op.status == "waiting"), None)


class CreateRequest(Data):
    mode: Literal["deepseek", "agent"] = "agent"
    intent: Intent = "ask"
    provider: str = Field(default="deepseek", min_length=1, max_length=32)
    model: str | None = Field(default=None, min_length=1, max_length=96)
    share_history: bool = False
    parent_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    allow_selected: bool = False
    allow_project: bool = False
    goal: str = Field(min_length=1, max_length=4000)
    consent: bool = False
    request_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    context: ContextPolicy = Field(default_factory=ContextPolicy)
    max_calls: int = Field(default=MAX_CALLS, ge=3, le=REQUEST_LIMIT)
    workspace_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    selected_files: list[str] = Field(default_factory=list, max_length=12)


class Credential(Data):
    key: SecretStr
    remember: bool = False
    override_environment: bool = False


UndoToken = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class RestoreRequest(Data):
    token: UndoToken
    also: list[UndoToken] = Field(default_factory=list, max_length=64)


class Decision(Data):
    allow: bool
    allow_for_run: bool = False
    feedback: str = Field(default="", max_length=300)


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status

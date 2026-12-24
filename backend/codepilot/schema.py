"""Stable browser-facing types shared by immutable traces and live tasks."""

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from . import PROJECT

Mode = Literal["recording", "replay", "demo", "deepseek"]
Status = Literal["running", "waiting", "completed", "cancelled", "failed", "incomplete", "submitted"]
Tool = Literal["list_files", "read_file", "test", "edit", "submit", "inspect"]
ActionStatus = Literal["queued", "waiting", "approved", "done", "failed", "rejected", "cancelled", "skipped"]
ACTIVE = {"running", "waiting"}
HISTORY = {"recording", "replay"}


def uid() -> str:
    return uuid4().hex


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Action(Data):
    id: str = Field(default_factory=uid)
    tool: Tool
    label: str
    command: str
    file: str | None = None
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


class RunHead(Data):
    id: str = Field(default_factory=uid)
    mode: Mode
    title: str
    status: Status
    created_at: str | None = None
    revision: int = 0


class Run(RunHead):
    goal: str
    project: str = PROJECT
    model: str
    rounds: list[Round] = Field(default_factory=list)
    answer: str | None = None
    error: str | None = None
    exit_status: str | None = None

    def head(self) -> RunHead:
        return RunHead(**{key: getattr(self, key) for key in RunHead.model_fields})

    def pending(self) -> Action | None:
        if not self.rounds:
            return None
        return next((op for op in self.rounds[-1].actions if op.status == "waiting"), None)


class CreateRequest(Data):
    mode: Literal["demo", "deepseek"]
    goal: str = Field(min_length=1, max_length=800)
    consent: bool = False
    request_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class Decision(Data):
    allow: bool
    feedback: str = Field(default="", max_length=300)


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status

"""Scoped tool results shared by the provider and the event log."""

import json

from .schema import Action

LOOKUP_LIMIT = 3


class TaskFailure(Exception):
    """Safe for the browser. Never include exception text, provider responses or credentials."""


class ToolHint(TaskFailure):
    """Return a recoverable lookup problem without performing an operation."""

    def __init__(self, detail: str, path: str | None = None):
        super().__init__(detail)
        self.path = path


def tool_result(action: Action) -> str:
    data = {
        "status": action.status,
        "file": action.file,
        "result": action.result,
        "feedback": action.feedback,
    }
    if action.tool == "search_code" and action.mode == "smart":
        data["mode"] = action.mode
    if action.path:
        data["path"] = action.path
    if action.start_line:
        data.update(start_line=action.start_line, end_line=action.end_line)
        if action.tool == "read_file" and action.status == "done" and action.result is not None:
            # Number only the model's copy. The trace, editor and patch matcher need
            # the exact source, including indentation and blank lines at page edges.
            lines = action.result.split("\n") if action.result else []
            data["result"] = "\n".join(f"L{n}|{line}" for n, line in enumerate(lines, action.start_line))
            data["end_line"] = action.start_line + len(lines) - 1 if lines else None
    if action.warning:
        data["warning"] = action.warning
    return json.dumps(data, ensure_ascii=False)

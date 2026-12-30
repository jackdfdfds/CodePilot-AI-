"""Observe results, never command strings. A tracker belongs to exactly one task."""

import hashlib
import json
from collections.abc import Sequence

from .schema import Action, Operation, Outcome, ProgressNotice, ToolReport


def fingerprint(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:24]


def report(
    operation: Operation,
    target: str,
    version: str,
    outcome: Outcome,
    summary: str,
    evidence: object,
) -> ToolReport:
    """Store only a concise summary and digest alongside the already scoped action."""
    return ToolReport(
        operation=operation,
        target=target,
        version=version,
        outcome=outcome,
        summary=summary,
        fingerprint=fingerprint(evidence),
    )


def lookup_target(op: Action) -> str:
    if op.tool == "search_code" and op.query:
        prefix = "智能检索 · " if op.mode == "smart" else ""
        return f"{prefix}{op.path or '.'} · {op.query.casefold()}"
    return op.file or op.path or "."


def unsuccessful(op: Action, version: str) -> ToolReport:
    # Never persist unvalidated model arguments or fold arbitrary user feedback into the identity.
    if op.status == "rejected":
        return report(op.tool, lookup_target(op), version, "denied", "已拒绝访问", None)
    return report(op.tool, lookup_target(op), version, "error", "操作未完成", op.warning)


def recorded_test(suite: str, version: str, *, conditions: str, returncode: int, output: str) -> ToolReport:
    """Accept an existing test observation. No command parser or execution endpoint."""
    return report(
        "run_tests",
        suite,
        version,
        "data" if returncode == 0 else "error",
        f"测试退出码 {returncode}",
        (conditions, returncode, output),
    )


def _reason(items: Sequence[ToolReport], count: int) -> str:
    first = items[0]
    if all(item.outcome == "denied" for item in items):
        reason = "请求了已拒绝的操作"
    elif all(item.outcome == "error" for item in items):
        reason = "遇到了相同的错误"
    elif all(item.operation == first.operation and item.target == first.target for item in items):
        reason = {
            "search_code": "搜索同一关键词，未找到匹配项"
            if first.outcome == "empty"
            else "搜索同一关键词，结果没有变化",
            "list_files": "查看同一目录，没有发现新文件",
            "read_file": "读取同一文件片段，没有获得新内容",
            "run_tests": "在相同条件下复测，结果没有变化",
            "view_diff": "查看同一份差异，没有新的变更",
            "propose_patch": "尝试相同的修改，没有产生变更",
        }[first.operation]
    else:
        reason = "重复了相同的操作，没有获得新信息"
    return f"连续 {count} 轮{reason}。"


class ProgressTracker:
    """Compare consecutive tool rounds, including parallel batches, but never count a summary."""

    def __init__(self):
        self._previous: set[tuple[str, ...]] = set()
        self._count = 0

    def check(self, items: Sequence[ToolReport]) -> ProgressNotice | None:
        if not items:
            return None
        current = {(r.operation, r.target, r.version, r.outcome, r.fingerprint) for r in items}
        # A batch can contain duplicates or be reordered. Give the model a chance
        # to see the results before counting another attempt. A real write always
        # breaks the streak, even if the operation didn't produce stdout.
        changed = any(r.outcome == "changed" for r in items)
        repeated = not changed and current <= self._previous
        recovering = self._count >= 2 and not repeated
        fresh_data = any(key[3] == "data" for key in current - self._previous)
        self._previous = set() if changed else current
        self._count = self._count + 1 if repeated else 1
        if recovering:
            if changed:
                message = "工作副本已更新。"
            elif fresh_data:
                message = "已获得新的查询结果。"
            else:
                message = "已调整查询，暂未获得新资料。"
            return ProgressNotice(kind="recovered", count=1, message=message)
        if not repeated:
            return None
        return ProgressNotice(
            kind="warning" if self._count == 2 else "pause",
            count=self._count,
            message=_reason(items, self._count),
        )

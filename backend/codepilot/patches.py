"""Build one immutable change set from the slices actually approved for an edit task."""

import difflib
import os
import re
import stat
import tempfile
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from .catalog import Secrets, sensitive
from .progress import fingerprint, report
from .schema import Action, Data, PatchInfo
from .signatures import SIGNATURE_RISK, signature_changed
from .tools import TaskFailure, ToolHint
from .workspaces import (
    MAX_FILE_BYTES,
    PRIVATE_DATA,
    WORKSPACE_TOOLS,
    LocalProject,
    blocked_entry,
    is_source,
    linked,
    source_text,
)

MAX_CHANGES = 12
MAX_PATCH_BYTES = 2 * 1024 * 1024
PATCH_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_patch",
        "description": (
            "一次提交所有拟议变更供用户审查。仅在独立副本生成，成功即结束，不会写入用户项目。"
            "replace 用已读取且能唯一定位的原文替换，保留缩进。可对同一文件指定多处不重叠的原文。"
            "add 提供新文件全文，delete 需要先完整读取。文件路径相对项目根目录。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "用中文说明修改原因、影响与建议验证步骤。"},
                "changes": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_CHANGES,
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string"},
                            "operation": {"type": "string", "enum": ["replace", "add", "delete"]},
                            "old_text": {
                                "type": "string",
                                "description": "replace 时填原文，其他填空字符串。",
                            },
                            "new_text": {
                                "type": "string",
                                "description": "替换内容或新增文件全文，delete 填空字符串。",
                            },
                        },
                        "required": ["file", "operation", "old_text", "new_text"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["summary", "changes"],
            "additionalProperties": False,
        },
    },
}


class Edit(Data):
    file: str = Field(min_length=1, max_length=360)
    operation: Literal["replace", "add", "delete"]
    old_text: str = Field(default="", max_length=32000)
    new_text: str = Field(default="", max_length=64000)


class Proposal(Data):
    summary: str = Field(min_length=1, max_length=4000)
    changes: list[Edit] = Field(min_length=1, max_length=MAX_CHANGES)


class FileChange(Data):
    path: str
    # None is an absent path. An empty string is an existing, empty file.
    before: str | None
    after: str | None
    mode: int
    additions: int
    deletions: int
    risks: list[str]

    @property
    def kind(self) -> str:
        return "added" if self.before is None else "deleted" if self.after is None else "modified"


class Patch(Data):
    root_id: tuple[int, int]
    files: list[FileChange]
    version: str = ""
    # Populated on apply only. Never remove an existing directory when undoing an addition.
    created_dirs: dict[str, tuple[int, int]] = Field(default_factory=dict)

    def info(self) -> PatchInfo:
        return PatchInfo(
            files=len(self.files),
            additions=sum(f.additions for f in self.files),
            deletions=sum(f.deletions for f in self.files),
        )


def identity(path: Path) -> tuple[int, int]:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or linked(info) or path.resolve(strict=True) != path:
        raise TaskFailure("项目目录已变更或包含链接。")
    return info.st_dev, info.st_ino


def valid_path(path: str, secrets: Secrets) -> bool:
    parts = path.split("/")
    return (
        0 < len(path) <= 360
        and len(parts) <= 40
        and path == path.strip()
        and not sensitive(path, secrets)
        and is_source(parts[-1])
        and all(
            not blocked_entry(p)
            and p.isprintable()
            and len(p.encode("utf-8")) <= 255
            and not any(c in '<>"|?*' for c in p)
            and not re.fullmatch(
                r"(?i)(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])", p.split(".")[0].rstrip()
            )
            for p in parts
        )
    )


def is_acceptance(path: str) -> bool:
    return "acceptance" in path.casefold().split("/")[:-1]


def describe(path: str, before: str | None, after: str | None, mode: int) -> FileChange:
    original = (before or "").removeprefix("\ufeff").splitlines(keepends=True)
    updated = (after or "").removeprefix("\ufeff").splitlines(keepends=True)
    # Avoid a quadratic whole-file comparison when the change is a small local edit.
    start = end = 0
    limit = min(len(original), len(updated))
    while start < limit and original[start] == updated[start]:
        start += 1
    while end < limit - start and original[-1 - end] == updated[-1 - end]:
        end += 1
    middle = difflib.SequenceMatcher(
        None, original[start : len(original) - end], updated[start : len(updated) - end]
    )
    same = start + end + sum(block.size for block in middle.get_matching_blocks())
    additions, deletions = len(updated) - same, len(original) - same
    risks = []
    name = Path(path).name.lower()
    if after is None:
        risks.append("将删除文件")
    elif before and not after.strip():
        risks.append("将清空文件")
    elif before and name.endswith(".py") and signature_changed(before, after):
        risks.append(SIGNATURE_RISK)
    if (
        name
        in {"makefile", "dockerfile", "package.json", "pyproject.toml", "setup.py", "pom.xml", "cargo.toml"}
        or name.startswith("requirements")
        or name.endswith((".sh", ".ps1", ".bash", ".zsh", ".gradle"))
    ):
        risks.append("涉及构建、依赖或执行脚本")
    if name.startswith("test_") or "/tests/" in "/" + path.lower() or re.search(r"[._](test|spec)[._]", name):
        risks.append("涉及测试文件")
    if additions + deletions >= 100:
        risks.append("改动至少 100 行")
    return FileChange(
        path=path,
        before=before,
        after=after,
        mode=mode,
        additions=additions,
        deletions=deletions,
        risks=risks,
    )


def _match_advice(text: str, old: str, seen: set[int]) -> str:
    """Locate a copying error using only complete, approved lines. Never echo either string."""
    if re.search(r"(?m)^L\d+\|", old):
        return "请去掉 read_file 添加的 L数字| 行号，保留竖线后的缩进。"
    lines = text.split("\n")
    expected = old.split("\n")
    head = expected[0].strip()
    # An approximate location is a diagnostic only. Matching remains byte-exact
    # apart from the existing line-ending and BOM normalization.
    if head:
        starts = [i for i in seen if 1 <= i <= len(lines) and lines[i - 1].strip() == head]
        if len(starts) == 1:
            for n, fragment in enumerate(expected, starts[0]):
                if n not in seen or n > len(lines):
                    break
                if lines[n - 1] != fragment:
                    return f"请核对已读第 {n} 行附近的缩进、空行和原文，缩短为唯一片段。"
    return "请从已读内容逐字复制最短的唯一片段，核对缩进和空行，省略不必要的末尾换行。"


def replace_seen(before: str, edits: list[Edit], seen: set[int], *, explain: bool = True) -> str:
    """Match against the same base for all edits. Preserve BOM and untouched line endings byte for byte."""
    text = before.removeprefix("\ufeff")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    eol = re.search(r"\r\n|\r|\n", text)
    crlfs = [m.start() - i for i, m in enumerate(re.finditer("\r\n", text))]
    spans: list[tuple[int, int, str, int]] = []
    complete = len(seen) == normalized.count("\n") + int(bool(normalized) and not normalized.endswith("\n"))

    def problem(index: int, original: str, advice: str = "") -> ToolHint:
        if not explain:
            return ToolHint(original)
        return ToolHint(f"该文件第 {index} 处替换未生效。{advice or original}", edits[index - 1].file)

    def partial_error(index: int, original: str, old: str) -> ToolHint:
        # Do not distinguish a missing match from a duplicate or hit in an unread region.
        advice = "仅可修改已完整读取且唯一定位的原文。" + _match_advice(normalized, old, seen)
        return problem(index, original, advice)

    for index, edit in enumerate(edits, 1):
        old = edit.old_text.replace("\r\n", "\n").replace("\r", "\n")
        new = edit.new_text.replace("\r\n", "\n").replace("\r", "\n")
        if edit.operation != "replace" or not old.strip() or old == new:
            reason = "替换需要非空且有变化的 old_text，不能和新增或删除混用。"
            raise problem(index, reason, "新旧内容相同，请移除这项无变化的替换。" if old == new else reason)
        first = normalized.find(old)
        if first < 0 or normalized.find(old, first + 1) >= 0:
            reason = "替换原文未匹配或不唯一。请核实已读取的内容，保留缩进并增加上下文。"
            if not explain:
                raise ToolHint(reason)
            if not complete:
                raise partial_error(index, reason, old)
            if first >= 0:
                raise problem(index, reason, "原文不唯一，请在两侧补上已读的相邻原文以唯一定位。")
            raise problem(index, reason, "未匹配原文。" + _match_advice(normalized, old, seen))
        start_line = normalized.count("\n", 0, first) + 1
        last_line = start_line + old[:-1].count("\n")
        if not all(i in seen for i in range(start_line, last_line + 1)):
            reason = "仅可修改已完整读取的行。请先按行读取目标片段。"
            raise partial_error(index, reason, old)
        # Each CRLF occupies one extra character compared with a read_file result.
        start = first + bisect_left(crlfs, first)
        stop = first + len(old) + bisect_left(crlfs, first + len(old))
        spans.append((start, stop, new.replace("\n", eol.group() if eol else "\n"), index))
    right = len(text)
    for start, stop, new, index in sorted(spans, reverse=True):
        if stop > right:
            reason = "同一文件中的替换范围重叠，请合并后再提交。"
            raise problem(index, reason)
        text = text[:start] + new + text[stop:]
        right = start
    if not text and before:
        raise ToolHint("不能通过替换删除整个文件。确需删除时请明确使用 delete。")
    return ("\ufeff" if before.startswith("\ufeff") else "") + text


class EditProject(LocalProject):
    """Read permissions still flow through ReviewEnvironment. The only extra tool is a terminal proposal."""

    editing = True
    completion_guidance = True
    specs = [*WORKSPACE_TOOLS, PATCH_TOOL]

    def __init__(self, root: Path, name: str, key: Secrets, *, selected: list[str] | None = None):
        super().__init__(root, name, key, selected=selected)
        self.root_id = identity(self.root)
        self.originals: dict[str, tuple[str, int]] = {}
        self.seen: dict[str, set[int]] = defaultdict(set)
        self.patch: Patch | None = None
        self.summary = ""

    def preview(self, op: Action) -> dict:
        if not op.file or not op.start_line or not op.end_line:
            raise TaskFailure("缺少文件或行号。")
        raw = self._read(op.file)
        text = source_text(raw, self._key)
        self.verify_location(op.file, text)
        page = self._page(text, op.start_line, op.end_line)
        try:
            mode = stat.S_IMODE((self.root / op.file).lstat().st_mode)
        except OSError as exc:
            raise TaskFailure("目标文件已变化，请刷新后重试。") from exc
        baseline = (raw.decode("utf-8"), mode)
        # Never combine permissions from two different versions of the same file.
        if self.originals.setdefault(op.file, baseline) != baseline:
            raise TaskFailure("文件在两次读取之间发生了变化，请重新发起修改。")
        self.seen[op.file].update(range(page["start"], page["end"] + 1 - int(page["clipped"])))
        return page

    def _fully_read(self, path: str) -> bool:
        if path not in self.originals:
            return False
        original, _ = self.originals[path]
        return len(self.seen[path]) == len(original.removeprefix("\ufeff").splitlines())

    def has_unread_sources(self) -> bool:
        return any(not self._fully_read(path) for path in self._within(None))

    def plan(self, name: str, args: object) -> Action:
        if name != "propose_patch":
            return super().plan(name, args)
        try:
            proposal = Proposal.model_validate(args)
        except ValidationError as exc:
            raise ToolHint(
                "请提交 summary 和 1 到 12 处 changes，包含 file、operation、old_text 和 new_text。"
            ) from exc
        if (
            not proposal.summary.strip()
            or sensitive(proposal.summary, self._key)
            or PRIVATE_DATA.search(proposal.summary)
        ):
            raise TaskFailure("修改说明不可用，未生成变更。")
        try:
            self.patch = self._stage(proposal.changes)
        except ToolHint as exc:
            # Only use a specific path after _stage has validated the entire batch.
            if exc.path:
                raise
            paths = sorted({item.file for item in proposal.changes})
            raise ToolHint(str(exc), ", ".join(paths)) from exc
        except (OSError, ValueError, RuntimeError) as exc:
            raise TaskFailure("无法在独立副本中生成变更。请检查文件名与磁盘权限。") from exc
        self.summary = proposal.summary.strip()
        info = self.patch.info()
        targets = sorted(f.path for f in self.patch.files)
        self.patch.version = fingerprint((self.version, {f.path: f.after for f in self.patch.files}))
        return Action(
            tool="propose_patch",
            label="生成待审查的修改",
            command="propose_patch()",
            status="done",
            returncode=0,
            report=report(
                "propose_patch",
                ", ".join(targets),
                self.patch.version,
                "changed",
                f"{info.files} 个文件，+{info.additions} / −{info.deletions}",
                self.patch.version,
            ),
            result=f"已生成 {info.files} 个文件的修改，新增 {info.additions} 行，删除 {info.deletions} 行。未写入项目。",
        )

    def _stage(self, edits: list[Edit]) -> Patch:
        grouped: dict[str, list[Edit]] = defaultdict(list)
        for edit in edits:
            path = edit.file
            if (
                not valid_path(path, self._key)
                or path in self.excluded
                or self.selection
                and not any(path == s or s.endswith("/") and path.startswith(s) for s in self.selection)
            ):
                raise TaskFailure("目标文件超出本次授权范围或路径受限，未生成修改。")
            grouped[path].append(edit)
        if any(is_acceptance(path) for path in grouped):
            raise ToolHint("acceptance/ 是独立验收目录，不能通过补丁修改。")
        names = {path.casefold() for path in grouped}
        if len(names) != len(grouped) or any(
            parent.as_posix().casefold() in names for path in grouped for parent in Path(path).parents
        ):
            raise ToolHint("文件路径大小写冲突或与目录重名，请检查修改清单。")

        changes = []
        size = 0
        # Only copy the affected, approved text. Never copy a repository tree, credentials or links.
        with tempfile.TemporaryDirectory(prefix="codepilot-review-") as folder:
            for path, operations in grouped.items():
                target = Path(folder) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                operation = operations[0]
                if operation.operation == "add":
                    if len(operations) != 1 or operation.old_text or not operation.new_text:
                        raise ToolHint("新增文件需要一次提供完整的 new_text，old_text 应为空。")
                    if path in self.files:
                        raise ToolHint("新增目标已存在。请先读取，再用 replace 替换。")
                    before = None
                    mode = 0o666 if os.name == "nt" else 0o644
                    after = operation.new_text
                else:
                    if path not in self.originals or path not in self.files:
                        raise ToolHint(
                            "只能修改本次提问中已经获准读取的文件，请先 read_file。",
                            path if self.completion_guidance else None,
                        )
                    before, mode = self.originals[path]
                    if mode & 0o7000 or not mode & stat.S_IWUSR:
                        raise ToolHint("文件为只读或具有特殊权限，不能生成修改。")
                    target.write_bytes(before.encode("utf-8"))
                    if operation.operation == "delete":
                        if len(operations) != 1 or operation.old_text or operation.new_text:
                            raise ToolHint("删除文件需单独指定 delete，old_text 和 new_text 均留空。")
                        if not self._fully_read(path):
                            raise ToolHint("删除前必须完整读取该文件。")
                        after = None
                    else:
                        base = target.read_bytes().decode("utf-8")
                        if any(c in base for c in "\v\f\x1c\x1d\x1e\x85\u2028\u2029"):
                            raise ToolHint("文件包含非常规行分隔符，无法准确定位。")
                        after = replace_seen(
                            base, operations, self.seen[path], explain=self.completion_guidance
                        )
                if after == before:
                    raise ToolHint("没有产生实际变化，请检查替换内容。")
                if after is None:
                    target.unlink()
                else:
                    raw = after.encode("utf-8")
                    if len(raw) > MAX_FILE_BYTES:
                        raise ToolHint("修改后单个文件不能超过 512 KiB。")
                    source_text(raw, self._key)
                    target.write_bytes(raw)
                    after = target.read_bytes().decode("utf-8")
                size += sum(len(t.encode("utf-8")) for t in (before, after) if t is not None)
                if size > MAX_PATCH_BYTES:
                    raise ToolHint("变更前后的文件合计超过 2 MiB，请缩小修改范围。")
                changes.append(describe(path, before, after, mode))
        return Patch(root_id=self.root_id, files=changes)

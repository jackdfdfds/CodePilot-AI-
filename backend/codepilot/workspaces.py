"""Local, read-only project views. A model can address only a frozen collection of relative paths."""

import hashlib
import os
import re
import stat
from collections.abc import Callable, Iterator
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .retrieval import SearchIndex

from .catalog import Secrets, sensitive
from .progress import fingerprint, lookup_target, report
from .schema import Action, ServiceError
from .tools import TaskFailure, ToolHint

SOURCE_TYPES = frozenset(
    """
.py .pyi .js .jsx .ts .tsx .mjs .cjs .vue .svelte .html .css .scss .less
.java .kt .kts .scala .go .rs .cs .fs .cpp .c .h .hpp .cc .swift .m .php .rb .dart
.lua .sql .proto .sh .ps1 .r .toml .json .xml .yaml .yml .md .txt .rst .gradle .ex .exs .markdown .jsonc .ini .properties .dockerfile .bash .zsh .psm1
""".split()
)
SKIP = frozenset(
    """
node_modules __pycache__ target dist build out coverage vendor venv env site-packages
.idea .git .svn .hg .ssh .aws .gnupg .azure .kube .docker .config .venv .vscode
__pypackages__ windows system32 appdata programdata $recycle.bin
""".split()
)
PRIVATE_NAME = re.compile(
    r"(?i)(?:^|[._-])(?:secrets?|credentials?|passwords?|passwd|keystore|private[_-]?key|"
    r"id_rsa|id_ed25519|access[_-]?token|api[_-]?key|service[_-]?account|kubeconfig|"
    r"auth\.json|env|prod|production|local\.settings)(?:[._-]|$)"
)
PRIVATE_DATA = re.compile(
    r"(?i)-----BEGIN [\w ]*PRIVATE KEY-----|gh[pousr]_[a-z0-9]{20,}|github_pat_\w{16,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|(?:https?|postgres|mysql)://[^/\s:]+:[^/\s]+@|"
    r"""(?:^|[\s"'])(?:api[_-]?key|access[_-]?token|private[_-]?key|password|secret[_-]?key|client[_-]?secret)["']?\s*[:=]\s*["']?[a-z0-9_\-/.+=]{8,}"""
)
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 2500
MAX_LINES = 160
MAX_CHARS = 8000
MAX_SEARCH_BYTES = 8 * 1024 * 1024
MAX_SEARCH_FILES = 500
LINE_RANGE = {"type": "integer", "minimum": 1}
FOLDER = {"type": "string", "description": "项目相对目录，默认已选范围。"}

SPECS = [
    ("list_files", "递归列出指定目录内的相对文件名，不含文件内容。", {"path": FOLDER}, []),
    (
        "search_code",
        "默认精确搜索，smart 按语义定位。仅返回路径、符号及行号。",
        {
            "query": {"type": "string", "minLength": 2, "maxLength": 80},
            "path": FOLDER,
            "mode": {"type": "string", "enum": ["exact", "smart"]},
        },
        ["query"],
    ),
    (
        "read_file",
        "按相对路径读取源码。行号从 1 开始，单次最多 160 行、8000 字符。",
        {"file": {"type": "string"}, "start_line": LINE_RANGE, "end_line": LINE_RANGE},
        ["file"],
    ),
]
WORKSPACE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        },
    }
    for name, desc, props, required in SPECS
]


def blocked_entry(name: str) -> bool:
    return (
        not name
        or name.startswith(".")
        or name.endswith((" ", "."))
        or name.lower() in SKIP
        or bool(PRIVATE_NAME.search(name))
        or any(ord(c) < 32 or c in "/\\:" or 0x202A <= ord(c) <= 0x202E for c in name)
    )


def is_source(name: str) -> bool:
    lower = name.lower()
    if (
        blocked_entry(name)
        or lower.endswith((".min.js", ".min.css", ".lock.json"))
        or lower in {"package-lock.json", "yarn.lock"}
    ):
        return False
    return Path(lower).suffix in SOURCE_TYPES or lower in {"makefile", "dockerfile", "cmakelists.txt"}


def linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def check_root(path: str) -> Path:
    text = path.strip().strip('"')
    root = Path(text)
    if not root.is_absolute() or text.startswith(("//", "\\\\")) or any(ord(c) < 32 for c in text):
        raise ServiceError("请填写本机项目文件夹的绝对路径。", 422)
    if (
        root == Path(root.anchor)
        or root == Path.home()
        or blocked_entry(root.name)
        or any(p.lower() in SKIP or p == ".." for p in root.parts[1:])
    ):
        raise ServiceError("请选择具体项目，不能打开磁盘根目录、用户主目录或受限目录。", 422)
    try:
        if root.resolve(strict=True) != root or linked(root.lstat()) or not root.is_dir():
            raise ServiceError("只允许直接打开本机普通文件夹，不能使用链接或重定向。", 422)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ServiceError("找不到该文件夹或没有读取权限，请检查本机路径。", 422) from exc
    return root


def stamp(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def checked_bytes(root: Path, rel: str, signature: tuple[int, ...] | None, limit: int) -> bytes:
    """Both callers validate relative names first. Recheck every component and the opened handle."""
    target = root / rel
    changed = "文件在选择或审批后发生变化，已停止读取。请刷新项目后重新创建任务。"
    try:
        current = root
        for component in rel.split("/"):
            current = current / component
            if linked(current.lstat()):
                raise TaskFailure(changed)
        info = target.lstat()
        expected = signature if signature is not None else stamp(info)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > limit
            or stamp(info) != expected
            or target.resolve(strict=True) != target
        ):
            raise TaskFailure(changed)
        with target.open("rb") as stream:
            if stamp(os.fstat(stream.fileno())) != expected:
                raise TaskFailure(changed)
            raw = stream.read(limit + 1)
            if len(raw) > limit or stamp(os.fstat(stream.fileno())) != expected:
                raise TaskFailure(changed)
        return raw
    except (OSError, RuntimeError, ValueError) as exc:
        raise TaskFailure(changed) from exc


def sources(root: Path) -> Iterator[tuple[str, os.stat_result]]:
    # A bounded walk avoids scanning virtual environments or following directory junctions.
    stack = [root]
    inspected = 0
    while stack:
        folder = stack.pop()
        try:
            if folder.resolve(strict=True) != folder or linked(folder.lstat()):
                continue
            with os.scandir(folder) as listing:
                for entry in listing:
                    inspected += 1
                    if inspected > 30000:
                        yield "", root.stat()
                        return
                    if blocked_entry(entry.name):
                        continue
                    try:
                        info = Path(entry.path).lstat()
                    except OSError:
                        continue
                    if linked(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(Path(entry.path))
                    elif (
                        stat.S_ISREG(info.st_mode)
                        and info.st_nlink == 1
                        and info.st_size <= MAX_FILE_BYTES
                        and is_source(entry.name)
                    ):
                        rel = Path(entry.path).relative_to(root).as_posix()
                        if len(rel) <= 360:
                            yield rel, info
        except (OSError, RuntimeError):
            continue


class LocalProject:
    specs = WORKSPACE_TOOLS
    editing = False

    def __init__(
        self,
        root: Path,
        name: str,
        key: Secrets,
        *,
        selected: list[str] | None = None,
        allow_empty: bool = False,
    ):
        self.root = check_root(str(root))
        self.name = name
        self._key = key
        self.excluded: set[str] = set()
        self.search_index: SearchIndex | None = None
        self.check_search: Callable[[], None] = lambda: None
        self._located: dict[str, str] = {}
        self.limited = False
        files: dict[str, tuple[int, ...]] = {}
        for rel, info in sources(self.root):
            if not rel or len(files) == MAX_FILES:
                self.limited = True
                break
            if not sensitive(rel, key):
                files[rel] = stamp(info)
        if not files and not allow_empty:
            raise ServiceError("未找到可分析的源码或文档。请检查权限、文件类型及大小。", 422)
        self.selection = tuple(selected or ())
        ordered = sorted(files, key=lambda p: (p.count("/"), p.casefold()))
        if selected:
            included = {}
            for entry in selected:
                # Trailing slash distinguishes a directory from a same-prefix file.
                matches = (
                    [p for p in ordered if p.startswith(entry)]
                    if entry.endswith("/")
                    else [entry]
                    if entry in files
                    else []
                )
                if not matches or selected.count(entry) != 1:
                    raise ServiceError("选中的文件或目录已不可用，请刷新项目后再试。", 422)
                for p in matches:
                    included[p] = files[p]
            self.files = included
        else:
            self.files = {rel: files[rel] for rel in ordered}
        self.directories = {rel[:i] for rel in self.files for i, ch in enumerate(rel) if ch == "/"}

    @cached_property
    def version(self) -> str:
        # This is the frozen selection, not an authorization token. The actual
        # read still verifies stamps and links, including after a pause.
        return fingerprint(self.files)

    def prioritize(self, goal: str) -> None:
        # A directory at the start of a question should appear even in a capped root listing.
        text = goal.strip().lstrip("@").replace("\\", "/").removeprefix("./")
        folder = max((d + "/" for d in self.directories if text.startswith(d + "/")), key=len, default="")
        if folder:
            self.files = dict(sorted(self.files.items(), key=lambda item: not item[0].startswith(folder)))

    def catalog(self) -> dict:
        return {
            "files": [{"path": rel, "size": metadata[2]} for rel, metadata in self.files.items()],
            "limited": self.limited,
        }

    def exclude(self, file: str | None):
        if file:
            self.excluded.add(file)

    def _model_path(self, value: object) -> str:
        """Canonicalize only within the already enumerated project, never by opening a model path."""
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ToolHint("文件名应为项目内的相对路径，请从授权范围内选择文件或目录。")
        path = value.strip().replace("\\", "/")
        if path.startswith("/") or ":" in path or len(path) > 500 or sensitive(path, self._key):
            raise TaskFailure("路径超出授权范围。请使用项目内的相对路径，例如 src/main.py。")
        parts = [part for part in path.split("/") if part and part != "."]
        if any(blocked_entry(part) for part in parts):
            raise TaskFailure("路径超出授权范围。请在项目文件面板中选择可用的文件。")
        path = "/".join(parts)
        if not path or path in self.files or path in self.directories:
            return path
        # Some models repeat the workspace name when copying a path from the question.
        if parts[0] == self.name and len(parts) > 1:
            suffix = "/".join(parts[1:])
            if suffix in self.files or suffix in self.directories:
                return suffix
        # With one selected directory, a model may use names relative to that directory.
        # Resolve only exact matches in the frozen catalog, never on the host filesystem.
        if len(self.selection) == 1 and self.selection[0].endswith("/"):
            folder = self.selection[0]
            relative = folder + path
            if relative in self.files or relative in self.directories:
                return relative
            if len(parts) == 1:
                raise ToolHint("所选目录中找不到这个名称。请使用 list_files 返回的项目相对路径。")
        if self.selection and not any(
            entry.endswith("/") and path.startswith(entry) for entry in self.selection
        ):
            raise TaskFailure("目标不在本次授权范围。请调整输入框中的文件或目录选择后再发送。")
        raise ToolHint("项目中没有这个路径。请先用 list_files 查看上级目录，再按返回的相对路径查询。", path)

    def plan(self, name: str, args: object) -> Action:
        if name not in {"list_files", "search_code", "read_file"}:
            raise TaskFailure("工具不在授权范围。当前可查看目录、搜索和读取项目文件。")
        if not isinstance(args, dict):
            raise ToolHint("参数格式有误，请用对象传递参数。")
        if name in {"list_files", "search_code"}:
            args = dict(args)
            path = self._model_path(args.pop("path", None))
            if name == "list_files" and not args:
                return self._list_action(path)
            if name == "search_code" and "query" in args and set(args) <= {"query", "mode"}:
                mode = args.get("mode", "exact")
                if mode not in ("exact", "smart"):
                    raise ToolHint("搜索模式 mode 仅支持 exact 或 smart。")
                q = args["query"]
                if (
                    isinstance(q, str)
                    and 2 <= len(q.strip()) <= 80
                    and q.isprintable()
                    and not sensitive(q, self._key)
                ):
                    return Action(
                        tool="search_code",
                        path=path or None,
                        query=q.strip(),
                        mode=mode,
                        label="智能检索" if mode == "smart" else "搜索代码",
                        command=f"search_code({q.strip()!r}"
                        + (f", path={path!r}" if path else "")
                        + (", mode='smart')" if mode == "smart" else ")"),
                    )
                raise ToolHint("请使用 2 到 80 个普通字符搜索，或改用 list_files 查找文件。")
            raise ToolHint("请按工具说明传入相对路径 path，搜索时还需提供 query。")
        args = dict(args)
        if "file" not in args and "path" in args:
            args["file"] = args.pop("path")
        if not set(args) <= {"file", "start_line", "end_line"}:
            raise ToolHint("读取范围由 file、start_line 和 end_line 指定，请省略其他参数。")
        rel = self._model_path(args.get("file"))
        if not rel:
            raise ToolHint("请用 file 指定文件名，查看目录请用 list_files。")
        if rel in self.directories:
            return self._list_action(rel)
        start = args.get("start_line")
        end = args.get("end_line")
        if isinstance(start, str) and re.fullmatch("[0-9]{1,7}", start):
            start = int(start)
        if isinstance(end, str) and re.fullmatch("[0-9]{1,7}", end):
            end = int(end)
        if start is None or type(start) is int and start == 0:
            start = 1
        if type(start) is not int or not 1 <= start <= 1_000_000:
            raise ToolHint("起始行需要是从 1 开始的整数。", rel)
        limit = min(start + MAX_LINES - 1, 1_000_000)
        if end is None:
            end = limit
        if type(end) is not int or end < start:
            raise ToolHint("结束行应不小于起始行，也可以省略结束行。", rel)
        warning = f"本段最多读取 {MAX_LINES} 行，后续可从第 {limit + 1} 行继续。" if end > limit else None
        end = min(end, limit)
        return Action(
            tool="read_file",
            file=rel,
            start_line=start,
            end_line=end,
            label=f"读取 {Path(rel).name}",
            command=f"read_file({rel!r}, {start}, {end})",
            warning=warning,
        )

    def _list_action(self, path: str) -> Action:
        return Action(
            tool="list_files",
            path=path or None,
            label="浏览项目目录",
            command=f"list_files(path={path!r})" if path else "list_files()",
        )

    def _within(self, path: str | None) -> Iterator[str]:
        for rel in self.files:
            if rel not in self.excluded and (not path or rel == path or rel.startswith(path + "/")):
                yield rel

    def _read(self, rel: str) -> bytes:
        if rel not in self.files or rel in self.excluded:
            raise TaskFailure("文件不在本次可访问范围。")
        return checked_bytes(self.root, rel, self.files[rel], MAX_FILE_BYTES)

    def _text(self, rel: str) -> str:
        return source_text(self._read(rel), self._key)

    def find(self, query: str, path: str | None = None, *, with_version=False) -> dict:
        needle = query.casefold()
        matches = []
        used = skipped = scanned = 0
        limited = False
        for rel in self._within(path):
            metadata = self.files[rel]
            if used + metadata[2] > MAX_SEARCH_BYTES or scanned >= MAX_SEARCH_FILES or len(matches) >= 40:
                limited = True
                break
            scanned += 1
            used += metadata[2]
            try:
                text = self._text(rel)
                lines = text.splitlines()
            except TaskFailure:
                skipped += 1
                continue
            numbers = []
            for number, line in enumerate(lines, 1):
                if needle in line.casefold():
                    numbers.append(number)
                    if len(numbers) == 6:
                        break
            if numbers:
                hit = {"path": rel, "lines": numbers}
                if with_version:
                    hit["version"] = text_version(text)
                matches.append(hit)
        return {
            "matches": matches,
            "scanned": scanned,
            "skipped": skipped,
            "limited": limited or self.limited,
        }

    def search(self, op: Action) -> dict:
        if op.mode == "smart" and self.search_index is not None:
            result = self.search_index.search(self, op.query, op.path, check=self.check_search)
            for item in result["matches"]:
                if "version" in item:
                    self._located[item["path"]] = item["version"]
            return result
        result = self.find(op.query, op.path)
        if op.mode == "smart":
            result.update(engine="exact", warning="本地索引不可用，已改用精确搜索。")
        return result

    def verify_location(self, file: str, text: str):
        if file in self._located and self._located[file] != text_version(text):
            raise TaskFailure("文件在检索后发生变化，请重新搜索后读取。")

    def document(self, file: str) -> dict:
        """The local reader can render a complete document without crossing model page limits."""
        text = self._text(file)
        total = len(text.splitlines())
        return {"text": text, "start": 1, "end": total, "total": total, "clipped": False}

    def preview(self, op: Action) -> dict:
        if not op.file or not op.start_line or not op.end_line:
            raise TaskFailure("缺少文件或行号。")
        text = self._text(op.file)
        self.verify_location(op.file, text)
        return self._page(text, op.start_line, op.end_line)

    @staticmethod
    def _page(text: str, start: int, end: int) -> dict:
        lines = text.splitlines()
        page: list[str] = []
        size = 0
        clipped = False
        for line in lines[start - 1 : end]:
            # Finish on a line boundary so the next page never skips a partial line.
            if page and size + 1 + len(line) > MAX_CHARS:
                break
            clipped = len(line) > MAX_CHARS
            size += len(line) + int(bool(page))
            page.append(line[:MAX_CHARS])
        return {
            "text": "\n".join(page),
            "total": len(lines),
            "start": start,
            "end": start + len(page) - 1,
            "clipped": clipped,
        }

    def observe(self, op: Action) -> str:
        if op.tool == "list_files":
            result = []
            size = 0
            clipped = False
            for rel in self._within(op.path):
                if len(result) >= 180 or size + len(rel) > MAX_CHARS:
                    clipped = True
                    break
                result.append(rel)
                size += len(rel) + 1
            op.report = report(
                op.tool,
                lookup_target(op),
                self.version,
                "data" if result else "empty",
                f"列出 {len(result)} 个文件",
                result,
            )
            if clipped:
                result.append("… 文件列表已截取，可使用 search_code 按关键词定位。")
            return "\n".join(result) or "当前范围内没有其他可用文件。"
        if op.tool == "search_code" and op.query:
            found = self.search(op)
            matches = found["matches"]
            op.warning = found.get("warning")
            smart = found.get("engine") in ("hybrid", "bm25")
            op.report = report(
                op.tool,
                lookup_target(op),
                self.version,
                "data" if matches else "empty",
                f"定位 {len(matches)} 个片段" if smart else f"匹配 {len(matches)} 个文件",
                matches,
            )
            if smart:
                lines = [
                    f"{item['path']} 第 {item['start']}-{item['end']} 行 · {item['symbol'] or '模块/文本'}"
                    for item in matches
                ]
                lines.append("仅供定位。请用 read_file 读取原文后再引用或修改。")
            else:
                lines = [f"{item['path']} 第 {', '.join(map(str, item['lines']))} 行" for item in matches]
            lines.append(
                f"已检查 {found['scanned']} 个文件，跳过 {found['skipped']} 个。"
                + ("搜索范围或结果已截取。" if found["limited"] else "")
            )
            return "\n".join(lines)[:MAX_CHARS]
        if op.tool == "read_file" and op.file and op.start_line and op.end_line:
            page = self.preview(op)
            start, end = page["start"], page["end"]
            count = end - start + 1
            op.report = report(
                op.tool,
                f"{op.file}:{start}-{end}" if count else f"{op.file}:{start}",
                self.version,
                "data" if count else "empty",
                f"返回 {count} 行",
                page["text"],
            )
            if op.warning and page["end"] == page["total"]:
                op.warning = None
            if page["start"] > page["total"]:
                op.warning = f"文件共 {page['total']} 行，请求的行范围没有内容。"
            elif page["clipped"]:
                op.warning = f"第 {page['start']} 行超过字符上限，仅展示前 {MAX_CHARS} 个字符。"
            elif page["end"] < min(op.end_line, page["total"]):
                op.warning = f"本段返回至第 {page['end']} 行，可从第 {page['end'] + 1} 行继续。"
            return page["text"]
        raise TaskFailure("只允许在本次授权范围内进行只读操作。")


def text_version(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def source_text(raw: bytes, key: Secrets) -> str:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise TaskFailure("文件不是 UTF-8 文本，已跳过。") from exc
    if "\x00" in text or sensitive(text, key) or PRIVATE_DATA.search(text):
        raise TaskFailure("该文件可能含有凭证或二进制数据，已拦截内容。")
    return text

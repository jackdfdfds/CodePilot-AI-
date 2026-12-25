"""Local, read-only project views. A model can address only a frozen collection of relative paths."""

import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path

from .providers import sensitive
from .schema import Action, ServiceError
from .tools import TaskFailure

SOURCE_TYPES = frozenset(
    """
.py .pyi .js .jsx .ts .tsx .mjs .cjs .vue .svelte .html .css .scss .less
.java .kt .kts .scala .go .rs .cs .fs .cpp .c .h .hpp .cc .swift .m .php .rb .dart
.lua .sql .proto .sh .ps1 .r .toml .json .xml .yaml .yml .md .txt .rst .gradle .ex .exs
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
SPECS = [
    ("list_files", "列出已选择范围中的相对文件名，不含文件内容。", {}, []),
    (
        "search_code",
        "在可用文本中按字面量查找，返回相对路径与行号，不返回源码。",
        {"query": {"type": "string", "minLength": 2, "maxLength": 80}},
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
    practice = False
    specs = WORKSPACE_TOOLS

    def __init__(self, root: Path, name: str, key: str, *, selected: list[str] | None = None):
        self.root = check_root(str(root))
        self.name = name
        self._key = key
        self.excluded: set[str] = set()
        self.limited = False
        files: dict[str, tuple[int, ...]] = {}
        for rel, info in sources(self.root):
            if not rel or len(files) == MAX_FILES:
                self.limited = True
                break
            if not sensitive(rel, key):
                files[rel] = stamp(info)
        if selected and (len(set(selected)) != len(selected) or not set(selected).issubset(files)):
            raise ServiceError("选中的文件已不可用，请刷新工作区后再试。", 422)
        if not files:
            raise ServiceError("未找到可分析的源码或文档。请检查权限、文件类型及大小。", 422)
        ordered = selected or sorted(files, key=lambda p: (p.count("/"), p.casefold()))
        self.files = {rel: files[rel] for rel in ordered}

    def catalog(self) -> dict:
        return {
            "files": [{"path": rel, "size": metadata[2]} for rel, metadata in self.files.items()],
            "limited": self.limited,
        }

    def exclude(self, file: str | None):
        if file:
            self.excluded.add(file)

    def plan(self, name: str, args: dict) -> Action:
        if name == "list_files" and args == {}:
            return Action(tool="list_files", label="浏览项目目录", command="list_files()")
        if name == "search_code" and isinstance(args, dict) and set(args) == {"query"}:
            q = args["query"]
            if (
                isinstance(q, str)
                and 2 <= len(q.strip()) <= 80
                and q.isprintable()
                and not sensitive(q, self._key)
            ):
                return Action(
                    tool="search_code",
                    query=q.strip(),
                    label="搜索代码",
                    command=f"search_code({q.strip()!r})",
                )
        if name == "read_file" and isinstance(args, dict) and set(args) <= {"file", "start_line", "end_line"}:
            rel = args.get("file")
            start = args.get("start_line", 1)
            end = args.get("end_line", start + MAX_LINES - 1 if type(start) is int else 0)
            if (
                isinstance(rel, str)
                and rel in self.files
                and type(start) is int
                and type(end) is int
                and 1 <= start <= end <= 1_000_000
                and end - start < MAX_LINES
            ):
                return Action(
                    tool="read_file",
                    file=rel,
                    start_line=start,
                    end_line=end,
                    label=f"读取 {Path(rel).name}",
                    command=f"read_file({rel!r}, {start}, {end})",
                )
        raise TaskFailure("该工具、路径或参数不在本次工作区授权范围内。")

    def _text(self, rel: str) -> str:
        if rel not in self.files or rel in self.excluded:
            raise TaskFailure("文件不在本次可访问范围。")
        target = self.root / rel
        changed = "文件在选择或审批后发生变化，已停止读取。请刷新项目后重新创建任务。"
        try:
            current = self.root
            for component in rel.split("/"):
                current = current / component
                if linked(current.lstat()):
                    raise TaskFailure(changed)
            info = target.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or stamp(info) != self.files[rel]
                or target.resolve(strict=True) != target
            ):
                raise TaskFailure(changed)
            with target.open("rb") as stream:
                if stamp(os.fstat(stream.fileno())) != self.files[rel]:
                    raise TaskFailure(changed)
                raw = stream.read(MAX_FILE_BYTES + 1)
                if len(raw) > MAX_FILE_BYTES or stamp(os.fstat(stream.fileno())) != self.files[rel]:
                    raise TaskFailure(changed)
            text = raw.decode("utf-8-sig")
        except UnicodeError as exc:
            raise TaskFailure("文件不是 UTF-8 文本，已跳过。") from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise TaskFailure(changed) from exc
        if "\x00" in text or sensitive(text, self._key) or PRIVATE_DATA.search(text):
            raise TaskFailure("该文件可能含有凭证或二进制数据，已拦截内容。")
        return text

    def find(self, query: str) -> dict:
        needle = query.casefold()
        matches = []
        used = skipped = scanned = 0
        limited = False
        for rel, metadata in self.files.items():
            if rel in self.excluded:
                continue
            if used + metadata[2] > MAX_SEARCH_BYTES or scanned >= MAX_SEARCH_FILES or len(matches) >= 40:
                limited = True
                break
            scanned += 1
            used += metadata[2]
            try:
                lines = self._text(rel).splitlines()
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
                matches.append({"path": rel, "lines": numbers})
        return {
            "matches": matches,
            "scanned": scanned,
            "skipped": skipped,
            "limited": limited or self.limited,
        }

    def preview(self, op: Action) -> dict:
        if not op.file or not op.start_line or not op.end_line:
            raise TaskFailure("缺少文件或行号。")
        lines = self._text(op.file).splitlines()
        page: list[str] = []
        size = 0
        clipped = False
        for line in lines[op.start_line - 1 : op.end_line]:
            # Finish on a line boundary so the next page never skips a partial line.
            if page and size + 1 + len(line) > MAX_CHARS:
                break
            clipped = len(line) > MAX_CHARS
            size += len(line) + int(bool(page))
            page.append(line[:MAX_CHARS])
        return {
            "text": "\n".join(page),
            "total": len(lines),
            "start": op.start_line,
            "end": op.start_line + len(page) - 1,
            "clipped": clipped,
        }

    def observe(self, op: Action) -> str:
        if op.tool == "list_files":
            result = []
            size = 0
            for rel in self.files:
                if rel in self.excluded:
                    continue
                if len(result) >= 180 or size + len(rel) > MAX_CHARS:
                    result.append("… 文件列表已截取，可使用 search_code 按关键词定位。")
                    break
                result.append(rel)
                size += len(rel) + 1
            return "\n".join(result)
        if op.tool == "search_code" and op.query:
            found = self.find(op.query)
            lines = [
                f"{item['path']} 第 {', '.join(map(str, item['lines']))} 行" for item in found["matches"]
            ]
            lines.append(
                f"已检查 {found['scanned']} 个文件，跳过 {found['skipped']} 个。"
                + ("搜索范围或结果已截取。" if found["limited"] else "")
            )
            return "\n".join(lines)[:MAX_CHARS]
        if op.tool == "read_file" and op.file and op.start_line and op.end_line:
            page = self.preview(op)
            if page["start"] > page["total"]:
                op.warning = f"文件共 {page['total']} 行，请求的行范围没有内容。"
            elif page["clipped"]:
                op.warning = f"第 {page['start']} 行超过字符上限，仅展示前 {MAX_CHARS} 个字符。"
            elif page["end"] < min(op.end_line, page["total"]):
                op.warning = f"达到字符上限，仅返回至第 {page['end']} 行。"
            return page["text"]
        raise TaskFailure("只允许在本次授权范围内进行只读操作。")

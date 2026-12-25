"""Read-only capabilities for the bundled, fingerprinted practice files."""

import hashlib
import json
import stat
from pathlib import Path

from . import PROJECT, ROOT
from .schema import Action

FILES = {
    "range_parser.py": "a45446f23b5d3518355e692a62dfc9235950811c30555b44ec8e70016306323a",
    "test_range_parser.py": "7bd748dd9d05e01ce31cc20f2eabc97c2e585aae229417794a4e72d919e55c38",
}
TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "查看练习目录中的文件名，不返回内容。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取一个练习文件的 UTF-8 源码。",
            "parameters": {
                "type": "object",
                "properties": {"file": {"type": "string", "enum": list(FILES)}},
                "required": ["file"],
                "additionalProperties": False,
            },
        },
    },
]


class TaskFailure(Exception):
    """Safe for the browser. Never include prompts, exception text, or provider bodies."""


def parse_tool(name: str, args: dict) -> Action:
    if name == "list_files" and args == {}:
        return Action(tool="list_files", label="浏览练习目录", command="list_files()")
    if name == "read_file" and isinstance(args, dict) and set(args) == {"file"}:
        file = args["file"]
        if isinstance(file, str) and file in FILES:
            return Action(tool="read_file", file=file, label="读取 " + file, command=f'read_file("{file}")')
    raise TaskFailure("模型请求了未开放的工具或参数，已在执行前拦截。")


class Practice:
    """Only the two reviewed source files can be returned, even after a local edit."""

    specs = TOOL_SPECS
    plan = staticmethod(parse_tool)
    name = PROJECT
    practice = True

    def __init__(self, project: Path = ROOT / PROJECT):
        self.project = project

    def exclude(self, file: str | None):
        # The practice project offers no cross-file search.
        pass

    def _regular(self, file: str) -> Path:
        target = self.project / file
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size > 16_384
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or target.resolve(strict=True) != self.project.absolute() / file
        ):
            raise TaskFailure("练习文件不再是项目内的普通文件，已阻止操作。")
        return target

    def observe(self, op: Action) -> str:
        try:
            if op.tool == "list_files" and op.file is None:
                return "\n".join(self._regular(name).name for name in FILES)
            if op.tool == "read_file" and op.file in FILES:
                with self._regular(op.file).open("rb") as stream:
                    content = stream.read(16_385).replace(b"\r\n", b"\n")
                if hashlib.sha256(content).hexdigest() != FILES[op.file]:
                    raise TaskFailure("文件与内置练习样例不一致，已停止读取和发送。")
                return content.decode("utf-8")
        except OSError as exc:
            raise TaskFailure("练习文件不可用，请检查项目中的 examples/buggy_app 目录。") from exc
        raise TaskFailure("此工具或路径不在练习范围内。")


def tool_result(action: Action) -> str:
    data = {
        "status": action.status,
        "file": action.file,
        "result": action.result,
        "feedback": action.feedback,
    }
    if action.start_line:
        data.update(start_line=action.start_line, end_line=action.end_line)
    if action.warning:
        data["warning"] = action.warning
    return json.dumps(data, ensure_ascii=False)

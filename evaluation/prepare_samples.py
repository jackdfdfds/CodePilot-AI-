"""Rebuild the reviewed fixtures. Refuse to publish arbitrary or changed raw histories."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from codepilot.schema import Action, Round, Run, Usage  # noqa: E402

PIN = {
    "analysis": (
        "deepseek_run.traj.json",
        "8712117fca85f8da4f0371e83c3c05ad4135d2d0270439d614b8f19acb90b5f9",
    ),
    "repair": ("replay.traj.json", "f8d16eccd7731aae0ab8ae7dbe78b4f9087e970b9cedf8057e7b4b1af50c1a66"),
}

# Round annotations are editorial summaries. Input prompts, raw provider responses and reasoning stay private.
NOTES = {
    "analysis": [
        ("查看项目目录", "列出工作目录和子目录，确认有哪些源文件。"),
        ("读取两个源文件", "同时读取解析器和单元测试，了解函数的输入与预期输出。"),
        ("运行单元测试", "初次运行发现 2 个失败用例。原任务只要求分析文件。"),
        ("遍历项目文件", "尝试获取文件大小和相对路径。"),
        ("确认工作路径", "检查当前工作目录并列出直接子项。"),
        ("检查文件路径", "尝试获取文件大小和绝对路径。"),
        ("再次遍历目录", "检查目录结构是否完整。"),
        ("获取文件清单", "改用单行命令后，返回了目录和文件清单。"),
    ],
    "repair": [
        ("复现测试失败", "运行原始测试，定位未通过的区间用例。"),
        ("查看解析器源码", "检查 parse_ranges 如何处理区间的结束位置。"),
        ("处理格式错误", "预设模型模拟了一次缺少工具动作的回复。本轮没有执行命令。"),
        ("修正区间右端点", "将 range(start, end) 改为 range(start, end + 1)，包含右端点。"),
        ("验证修复结果", "使用原来的 4 个测试用例，确认区间右端点与单值区间行为。"),
        ("提交任务结果", "结束信号已被框架接收。本轮没有再次运行测试。"),
    ],
}


def clean(s: str) -> str:
    s = re.sub(r'"[A-Za-z]:[^"\r\n]*?python\.exe"', "python", s)
    s = re.sub(r"[A-Za-z]:[^:\r\n]*?\\buggy_app", "examples/buggy_app", s)
    return s.replace("buggy_app\\", "buggy_app/").replace("\r\n", "\n")


def item(command: str, idx: str) -> Action:
    file = None
    if "unittest" in command:
        tool, label = "test", "运行单元测试"
    elif "write_text" in command:
        file = "range_parser.py"
        tool, label = "edit", "修改解析器"
    elif "print(open(" in command:
        file = "test_range_parser.py" if "test_range_parser" in command else "range_parser.py"
        tool, label = "read_file", f"读取 {file}"
    elif "COMPLETE_TASK" in command:
        tool, label = "submit", "发送结束信号"
    elif "getcwd" in command:
        tool, label = "inspect", "检查当前路径"
    else:
        tool, label = "list_files", "列出目录"
    return Action(id=idx, tool=tool, label=label, command=clean(command), file=file)


def normalize(data: dict, kind: str) -> Run:
    real = kind == "analysis"
    run = Run(
        id=f"sample-{kind}",
        mode="recording" if real else "replay",
        title="分析项目文件结构" if real else "修复区间解析的边界错误",
        goal="请用中文分析当前目录下的项目，告诉我每个文件的作用，不要修改任何文件。"
        if real
        else "修复 range_parser.py 中遗漏右端点的问题，确保所有单元测试通过。",
        model="deepseek-chat" if real else "DeterministicModel",
        status="incomplete" if real else "submitted",
        exit_status=data["info"].get("exit_status") or None,
        revision=1,
    )
    pending: dict[str, Action] = {}
    for msg in data["messages"]:
        extra = msg.get("extra", {})
        if msg["role"] == "assistant":
            if pending:
                raise ValueError("Missing output in the original trace")
            n = len(run.rounds) + 1
            title, note = NOTES[kind][n - 1]
            usage = extra.get("response", {}).get("usage")
            step = Round(number=n, title=title, note=note)
            if usage:
                step.usage = Usage(prompt=usage["prompt_tokens"], completion=usage["completion_tokens"])
            run.rounds.append(step)
            for i, raw in enumerate(extra.get("actions", []), start=1):
                op = item(raw["command"], f"{kind}-{n}-{i}")
                pending[raw.get("tool_call_id", op.id)] = op
                step.actions.append(op)
        elif extra.get("interrupt_type") == "FormatError":
            run.rounds[-1].warning = "FormatError · 缺少有效动作，框架写入反馈并允许重试。"
        elif "returncode" in extra:
            key = msg.get("tool_call_id") or next(iter(pending))
            op = pending.pop(key)
            op.returncode = extra["returncode"]
            op.status = "done" if op.returncode == 0 else "failed"
            output = extra.get("raw_output", "")
            if "\ufffd" in output:
                # Discard volume serial numbers, local paths and unreadable lines.
                output = "\n".join(s.strip() for s in output.splitlines() if re.search(r"\.(py|pyc)$", s))
                op.warning = "原始目录输出含乱码，回放仅保留可辨认的文件条目。"
            if not output and op.tool == "list_files":
                op.warning = "命令返回码为 0，但目录查询没有输出。"
                if len(run.rounds) == 7:
                    op.warning = "第 6、7 轮查询均为空。返回码 0 只代表命令结束，尚未获得目录清单。"
            op.result = clean(output)
        elif msg["role"] == "exit" and run.exit_status == "Submitted":
            op = pending.pop(next(iter(pending)))
            if op.tool != "submit":
                raise ValueError("Unexpected exit action")
            op.status = "done"
            op.result = "Submitted"
    if pending or len(run.rounds) != data["info"]["model_stats"]["api_calls"]:
        raise ValueError("Trace has unexpected pending actions or round count")
    return run


def prepare(source: Path, output: Path) -> None:
    for kind, (filename, fingerprint) in PIN.items():
        raw = (source / filename).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != fingerprint:
            raise ValueError(f"{filename} has changed. Review the new trace before updating the fingerprint.")
        run = normalize(json.loads(raw), kind)
        # Keep the reviewed V1.0 fixtures reproducible. They predate workspace
        # scopes, line ranges and context policies, so do not backfill them.
        text = run.model_dump_json(
            indent=2,
            exclude={
                "context": True,
                "max_calls": True,
                "selected_files": True,
                "workspace_id": True,
                "rounds": {
                    "__all__": {
                        "kind": True,
                        "context": True,
                        "summary": True,
                        "actions": {"__all__": {"query", "start_line", "end_line"}},
                    }
                },
            },
        )
        if re.search(
            r"(?i)(?:[a-z]:\\\\|/users/|/home/|\bsk-[a-z0-9_-]{8}|api_key|bearer |reasoning_content)", text
        ):
            raise ValueError("Unexpected private material")
        output.mkdir(exist_ok=True, parents=True)
        (output / f"{kind}.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="Directory with the two reviewed local trajectories")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation" / "fixtures")
    args = parser.parse_args()
    prepare(args.source, args.output)

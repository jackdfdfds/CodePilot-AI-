"""Isolated Playwright server. All provider traffic is intercepted by an in-process transport."""

import json
import os
import sys
import time
from pathlib import Path

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codepilot.app import create_app  # noqa: E402
from codepilot.catalog import KEY_NAMES  # noqa: E402

if __name__ == "__main__":
    for name in KEY_NAMES:
        os.environ.pop(name, None)


def paced_answer(*, citation=False):
    """Give the browser time to scroll, reconnect or stop before the last SSE frame."""

    def frame(delta, reason=None):
        choices = [{"delta": delta, "finish_reason": reason}]
        return ("data: " + json.dumps({"choices": choices}, ensure_ascii=False) + "\n\n").encode()

    yield frame({"reasoning_content": "private-planning"})
    if citation:
        yield frame({"content": "入口见 `run.py:1-2`。\n\n"})
    yield frame({"content": "## 请求流程\n\n先看 **请求入口**，再看[参数说明](https://docs.invalid/"})
    for part in (
        "routes)。\n\n",
        "```python\n",
        "def run():\n",
        "    return 42\n",
        "```\n\n",
        "| 文件 | 职责 |\n",
        "| --- | --- |\n",
        "| run.py | 启动 |\n\n",
    ):
        time.sleep(0.08)
        yield frame({"content": part})
    for i in range(1, 51):
        time.sleep(0.1)
        yield frame({"content": f"第 {i} 段 · 处理请求并返回结果。\n\n"})
    yield frame({"content": "流程结束。"}, "stop")
    yield b'data: {"choices":[],"usage":{"prompt_tokens":208,"completion_tokens":31}}\n\ndata: [DONE]\n\n'


def answer(request):
    payload = json.loads(request.content)
    messages = payload["messages"]
    goal = messages[1]["content"]
    if goal == "直接回答凭证检查" and request.headers.get("authorization") == "Bearer test-provider":
        return httpx.Response(401)
    if goal == "逐段介绍请求流程" and payload.get("stream"):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=paced_answer())
    results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
    if "流式核对入口" in goal and payload.get("stream") and any(r.get("file") for r in results):
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=paced_answer(citation=True)
        )
    calls = []
    total = 208
    finish = "stop"
    text = ""

    def ask(name, **args):
        calls.append(
            {
                "id": f"call_{len(messages)}_{len(calls)}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        )

    if payload.get("max_tokens", payload.get("max_completion_tokens")) == 480:
        text = "已检查项目中获准读取的文件。"
    elif "区间" in goal and any(t["function"]["name"] == "propose_patch" for t in payload.get("tools", [])):
        multiple = "补齐测试" in goal
        if not results:
            ask("read_file", file="range_parser.py")
            if multiple:
                ask("read_file", file="old_notes.md")
        elif any(r["status"] == "rejected" for r in results):
            text = "未获准查看实现，没有生成变更。"
        else:
            edits = [
                {
                    "operation": "replace",
                    "file": "range_parser.py",
                    "old_text": "range(start, end)",
                    "new_text": "range(start, end + 1)",
                }
            ]
            if multiple:
                edits.extend(
                    [
                        {
                            "operation": "add",
                            "file": "tests/test_ranges.py",
                            "new_text": "from range_parser import parse_ranges\n\n\ndef test_inclusive_range():\n    assert parse_ranges('1-3') == [1, 2, 3]\n",
                        },
                        {"operation": "delete", "file": "old_notes.md"},
                    ]
                )
            ask(
                "propose_patch",
                summary="Python 的 `range` 不包含结束值。把 `range_parser.py:4` 的上界改为 `end + 1`，让 `1-3` 返回 `[1, 2, 3]`，单点区间 `4-4` 也会返回 `[4]`。",
                changes=edits,
            )
    elif "长段落" in goal and "上一轮问答" not in goal:
        text = "## 回答起点\n\n" + "需要逐项核实结果。\n\n" * 55 + "回答末尾"
    elif "直接回答" in goal or "上一轮问答" in goal:
        text = "收到上一个回答。" if "上一轮问答" in goal else "已收到问题。"
    elif "核对引用行" in goal:
        if not results:
            ask("read_file", file="src/Main.java", start_line=790, end_line=824)
            ask("read_file", file="src/Main.java", start_line=790, end_line=798)
        else:
            text = "## 入口\n\n" + "检查参数和请求上下文，准备处理下一条消息。" * 55
            text += "\n\n`src/Main.java:796-804` 处理参数，`src/Main.java#L810-L812` 返回结果。\n\n"
            text += "继续核对执行顺序。\n\n" * 25
            text += "未读取的范围 `src/Main.java:810-900` 和文件 `run.py`。"
    elif len(messages) == 2 and "tools" in payload:
        ask("list_files")
    elif (
        len(results) == 1 and results[0]["status"] == "done" and not results[0]["file"] and "tools" in payload
    ):
        for name in results[0]["result"].splitlines()[:2]:
            ask("read_file", file=name, start_line=1, end_line=35)
        total = 2450
    else:
        names = [r["file"] for r in results if r.get("file") and r["status"] == "done"]
        text = "## 分析结果\n\n" + "\n".join(f"- 已核对 \x60{p}:1\x60。" for p in names)
        if "停止输出" in goal:
            finish = "length"
        if "检查格式" in goal:
            text += "\n\n| 语言 | 文件 |\n| --- | --- |\n| Python | 1 |\n\n"
            text += "\x60\x60\x60python\nprint('ok')\n\x60\x60\x60\n\n"
            text += "<script>alert(1)</script> ![image](https://invalid.example/chart.png)"
        if not names:
            text += "\n\n没有更多可读取的文件。"
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": text, "tool_calls": calls}, "finish_reason": finish}],
            "usage": {"prompt_tokens": total, "completion_tokens": 31},
        },
    )


if __name__ == "__main__":
    port = int(sys.argv[1])
    root = Path(__file__).resolve().parents[2]
    database = Path(os.environ["CODEPILOT_TEST_DB"]).resolve()
    if database == root / ".state" / "workbench.sqlite3":
        raise RuntimeError("Use an isolated test database")
    static = os.getenv("CODEPILOT_TEST_BUILD")
    app = create_app(
        db_path=database,
        key="test-provider" if not os.getenv("CODEPILOT_NO_MODEL") else "",
        transport=httpx.MockTransport(answer),
        source_transport=httpx.MockTransport(lambda _: httpx.Response(404)),
        static_path=Path(static).resolve() if static else None,
    )
    uvicorn.run(
        app, host="127.0.0.1", port=port, log_level="warning", access_log=False, ws="websockets-sansio"
    )

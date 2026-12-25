"""Isolated Playwright server. All provider traffic is intercepted by an in-process transport."""

import json
import os
import sys
from pathlib import Path

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codepilot.app import create_app  # noqa: E402
from codepilot.catalog import KEY_NAMES  # noqa: E402

if __name__ == "__main__":
    for name in KEY_NAMES:
        os.environ.pop(name, None)


def answer(request):
    payload = json.loads(request.content)
    messages = payload["messages"]
    goal = messages[1]["content"]
    if goal == "直接回答凭证检查" and request.headers.get("authorization") == "Bearer test-provider":
        return httpx.Response(401)
    results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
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
    elif "长段落" in goal and "上一轮问答" not in goal:
        text = "## 回答起点\n\n" + "需要逐项核实结果。\n\n" * 55 + "回答末尾"
    elif "直接回答" in goal or "上一轮问答" in goal:
        text = "收到上一个回答。" if "上一轮问答" in goal else "已收到问题。"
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

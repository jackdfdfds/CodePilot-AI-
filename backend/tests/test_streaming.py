"""SSE contracts, a paused upstream, reconnects and cancellation. No external traffic."""

import json
from threading import Event

import httpx
import pytest
from codepilot.catalog import DEEPSEEK, PROVIDERS, Target
from codepilot.providers import ProviderModel
from codepilot.tools import TaskFailure
from conftest import URL, approve, await_run, create, local_client, request_data
from test_catalog import configure
from test_provider import KEY


def frame(**values):
    return ("data: " + json.dumps(values, ensure_ascii=False) + "\r\n\r\n").encode()


def chat(text=None, *, reason=None, **extra):
    delta = {"content": text, **extra}
    return frame(choices=[{"delta": delta, "finish_reason": reason}])


def sse(*chunks):
    return httpx.Response(
        200, headers={"content-type": "text/event-stream; charset=utf-8"}, content=iter(chunks)
    )


DONE = b"data: [DONE]\n\n"
TARGET = Target(DEEPSEEK, DEEPSEEK.default, KEY, (KEY,))
USAGE = frame(choices=[], usage={"prompt_tokens": 22, "completion_tokens": 7})
CLAUDE_START = frame(type="message_start", message={"usage": {"input_tokens": 22}})
CLAUDE_END = frame(type="message_stop")


def claude_block(index, kind, **values):
    return frame(type="content_block_start", index=index, content_block={"type": kind, **values})


def claude_text(text, index=0):
    return frame(type="content_block_delta", index=index, delta={"type": "text_delta", "text": text})


def claude_stop(index):
    return frame(type="content_block_stop", index=index)


def claude_reason(reason):
    return frame(type="message_delta", delta={"stop_reason": reason}, usage={"output_tokens": 7})


def next_delta(ws):
    while True:
        packet = ws.receive_json()
        if packet["type"] == "answer":
            return packet
        assert all(event["kind"] in {"run.created", "model.requested"} for event in packet["events"])


@pytest.mark.parametrize("provider", [p.id for p in PROVIDERS])
def test_live_reply_before_completion_and_reconnect_without_reexecution(db, provider):
    first, second = Event(), Event()
    calls = []

    def chunks():
        yield b": heartbeat\r\n\r\n"
        if provider == "anthropic":
            yield CLAUDE_START
            yield claude_block(0, "thinking", thinking="private")
            yield claude_stop(0)
            yield claude_block(1, "text", text="")
            yield b"event: content_block_delta\r\n"
            data = claude_text("第一段", 1)
        else:
            yield chat(reasoning_content="private")
            data = chat("第一段")
        pos = data.index("第".encode()) + 1
        yield data[:pos]
        yield data[pos:]
        assert first.wait(5)
        yield claude_text("🌱", 1) if provider == "anthropic" else chat("🌱")
        assert second.wait(5)
        if provider == "anthropic":
            yield claude_stop(1)
            yield claude_block(2, "text", text="")
            yield claude_text("第二段", 2)
            yield claude_stop(2)
            yield claude_reason("end_turn")
            yield CLAUDE_END
        else:
            yield chat("\n第二段")
            yield chat(reason="stop")
            yield USAGE
            yield DONE

    def responder(req):
        calls.append(json.loads(req.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunks())

    with local_client(db, transport=httpx.MockTransport(responder)) as client:
        if provider != "deepseek":
            configure(client, provider)
        url = "ws://127.0.0.1/api/updates?stream=1"
        with client.websocket_connect(url, headers={"origin": URL}) as ws:
            path = create(client, request_data(provider=provider))
            packet = next_delta(ws)
            run = client.get(path).json()
            assert packet == {
                "type": "answer",
                "run_id": run["id"],
                "revision": run["revision"],
                "reset": True,
                "delta": "第一段",
            }
            assert run["status"] == "running" and run["answer"] is None
            assert calls[0]["stream"] is True
            cursor = client.get("/api/bootstrap").json()["cursor"]
            first.set()
            delta = next_delta(ws)
            assert not delta["reset"] and delta["delta"] == "🌱"
        with client.websocket_connect(f"{url}&after={cursor}", headers={"origin": URL}) as ws:
            assert next_delta(ws) == {**packet, "delta": "第一段🌱"}
            assert client.get("/api/bootstrap").json()["cursor"] == cursor
            second.set()
            result = await_run(client, path, "completed")
            assert result["answer"] == "第一段🌱\n第二段"
            assert result["rounds"][0]["usage"] == {"prompt": 22, "completion": 7}
            assert not client.app.state.store.live_answer()
            assert len(calls) == 1 and "private" not in str(result)
            assert [e["kind"] for e in client.get(path + "/events").json()] == [
                "run.created",
                "model.requested",
                "run.completed",
            ]


def test_stop_keeps_visible_prefix_and_closes_stream_before_late_content(db):
    resume, closed = Event(), Event()

    class PausedResponse(httpx.SyncByteStream):
        def __iter__(self):
            yield chat("已读部分")
            assert resume.wait(5)
            yield chat("迟到的数据")
            pytest.fail("cancelled stream should be closed")

        def close(self):
            closed.set()

    def responder(req):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=PausedResponse())

    with local_client(db, transport=httpx.MockTransport(responder)) as c:
        with c.websocket_connect("ws://127.0.0.1/api/updates?stream=1", headers={"origin": URL}) as ws:
            path = create(c)
            assert next_delta(ws)["delta"] == "已读部分"
            cancelled = c.post(path + "/cancel", json={}).json()
            assert cancelled["status"] == "cancelled" and cancelled["answer"] == "已读部分"
            resume.set()
            assert closed.wait(3)
            assert c.get(path).json() == cancelled
            assert not c.app.state.store.live_answer()


def test_network_loss_keeps_only_public_text_and_waits_for_an_explicit_followup(db):
    calls = []

    def disconnect():
        yield chat("可以继续的部分")
        raise httpx.ReadError("private network details")

    def respond(req):
        calls.append(json.loads(req.content))
        if len(calls) == 1:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=disconnect())
        return sse(
            chat("补充回答", reason="stop"), frame(usage={"prompt_tokens": 22, "completion_tokens": 7}), DONE
        )

    with local_client(db, transport=httpx.MockTransport(respond)) as c:
        run = await_run(c, create(c), "incomplete")
        assert run["answer"] == "可以继续的部分" and run["exit_status"] == "Interrupted"
        assert len(calls) == 1 and "private" not in str(run)
        followup = create(c, request_data(parent_id=run["id"], goal="继续"))
        result = await_run(c, followup, "completed")
        assert result["answer"] == "补充回答" and result["rounds"][0]["usage"]["completion"] == 7
        assert len(calls) == 2 and "可以继续的部分" in str(calls[1])


@pytest.mark.parametrize("provider", ["deepseek", "kimi", "anthropic"])
def test_fragmented_tool_arguments_require_approval_and_final_answer_excludes_private_fields(db, provider):
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        if provider == "anthropic":
            if len(requests) == 1:
                return sse(
                    CLAUDE_START,
                    claude_block(0, "tool_use", id="one", name="read_file", input={}),
                    *(
                        frame(
                            type="content_block_delta",
                            index=0,
                            delta={"type": "input_json_delta", "partial_json": value},
                        )
                        for value in ('{"file":"range_', 'parser.py"}')
                    ),
                    claude_stop(0),
                    claude_reason("tool_use"),
                    CLAUDE_END,
                )
            return sse(
                CLAUDE_START,
                claude_block(0, "text", text="已"),
                claude_text("核实"),
                claude_stop(0),
                claude_reason("end_turn"),
                CLAUDE_END,
            )
        if len(requests) == 1:
            return sse(
                chat(reasoning_content="private-"),
                chat(reasoning_content="meta"),
                chat(
                    tool_calls=[
                        {
                            "index": 0,
                            "id": "one",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"file":"range_'},
                        }
                    ]
                ),
                chat(tool_calls=[{"index": 0, "function": {"arguments": 'parser.py"}'}}]),
                chat(reason="tool_calls"),
                USAGE,
                DONE,
            )
        return sse(chat("已"), chat("核实", reason="stop"), USAGE, DONE)

    with local_client(db, transport=httpx.MockTransport(respond)) as client:
        if provider != "deepseek":
            configure(client, provider)
        path = create(client, request_data(provider=provider))
        waiting = await_run(client, path)
        assert waiting["answer"] is None and len(requests) == 1
        assert waiting["rounds"][0]["actions"][0]["file"] == "range_parser.py"
        assert client.app.state.store.live_answer() is None
        approve(client, path, waiting)
        run = await_run(client, path, "completed")
        assert run["answer"] == "已核实"
        assert len(requests) == 2 and "def parse_ranges" in str(requests[-1])
        assert ("private-meta" in str(requests[-1])) == (provider == "kimi")
        assert "private-meta" not in str(run)


def test_parallel_calls_keep_index_order_and_text_from_a_tool_turn_is_withdrawn(project):
    chunks = [
        chat("先检查文件"),
        chat(
            tool_calls=[
                {"index": 0, "id": "left", "function": {"name": "read_file", "arguments": '{"file":"range_'}},
                {"index": 1, "id": "right", "function": {"name": "read_file", "arguments": '{"file":"test_'}},
            ]
        ),
        chat(tool_calls=[{"index": 1, "type": None, "function": {"arguments": 'range_parser.py"}'}}]),
        chat(tool_calls=[{"index": 0, "function": {"arguments": 'parser.py"}'}}]),
        chat("不属于正文", reason="tool_calls"),
        USAGE,
        DONE,
    ]
    seen = []
    model = ProviderModel(
        TARGET, httpx.MockTransport(lambda req: sse(*chunks)), project=project, publish=seen.append
    )
    result = model.query([])
    assert [s for s in seen if s != ""] == ["先检查文件", None]
    assert result["content"] == ""
    assert [op["file"] for op in result["extra"]["actions"]] == ["range_parser.py", "test_range_parser.py"]
    assert [call["id"] for call in result["tool_calls"]] == ["left", "right"]


def test_summary_never_streams_to_chat_even_if_provider_uses_sse(project):
    model = ProviderModel(
        TARGET,
        httpx.MockTransport(lambda req: sse(chat("内部摘要", reason="stop"), DONE)),
        project=project,
        publish=lambda delta: pytest.fail("summary sent to user"),
    )
    assert model.query_text([])["content"] == "内部摘要"


@pytest.mark.parametrize("secret", [KEY, "sk-abcdefghijklm", "BeAreR  ABCDEFGHIJK"])
def test_split_credentials_never_reach_live_text(project, secret):
    def provider(req):
        return sse(chat("前文 "), *(chat(letter) for letter in secret), chat(reason="stop"), DONE)

    shown = []
    model = ProviderModel(TARGET, httpx.MockTransport(provider), project=project, publish=shown.append)
    with pytest.raises(TaskFailure, match="安全展示"):
        model.query([])
    assert "".join(shown) == "前文 "


@pytest.mark.parametrize(
    ("chunks", "status", "answer"),
    [
        ([chat("已有内容"), DONE], "incomplete", "已有内容"),
        ([chat("已有内容", reason="length"), DONE], "incomplete", "已有内容"),
        ([chat("已有内容"), frame(error={"message": "private"})], "failed", None),
        ([chat(reasoning_content="private"), DONE], "failed", None),
        ([chat("已有内容"), chat(reason="content_filter"), DONE], "failed", None),
        (
            [
                chat("先查看"),
                chat(
                    tool_calls=[
                        {"index": 0, "id": "a", "function": {"name": "list_files", "arguments": "{}"}}
                    ]
                ),
                DONE,
            ],
            "failed",
            None,
        ),
        ([chat("已有内容"), b"data: {invalid}\n\n"], "failed", None),
    ],
)
def test_partial_streams_never_approve_tools_or_succeed_silently(db, chunks, status, answer):
    with local_client(db, transport=httpx.MockTransport(lambda req: sse(*chunks))) as c:
        path = create(c, request_data(allow_project=True))
        run = await_run(c, path, status)
        assert not c.app.state.store.live_answer()
        assert run["answer"] == answer and "private" not in str(run)
        assert all(not step["actions"] for step in run["rounds"])
        assert len(run["rounds"]) == 1


@pytest.mark.parametrize("provider", [p.id for p in PROVIDERS])
def test_fragmented_patch_is_a_single_terminal_tool_for_every_provider(db, provider):
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        calls.append(payload)
        tools = [tool.get("function", tool)["name"] for tool in payload["tools"]]
        assert payload["stream"] and "propose_patch" in tools
        if len(calls) == 1:
            name = "read_file"
            args = {"file": "range_parser.py"}
        else:
            name = "propose_patch"
            args = {
                "summary": "明确返回值类型",
                "changes": [
                    {
                        "operation": "replace",
                        "file": "range_parser.py",
                        "old_text": "def parse_ranges(n):",
                        "new_text": "def parse_ranges(n: int) -> list[int]:",
                    }
                ],
            }
        data = json.dumps(args, ensure_ascii=False)
        parts = [data[i : i + 11] for i in range(0, len(data), 11)]
        if provider == "anthropic":
            return sse(
                CLAUDE_START,
                claude_block(0, "tool_use", id=name, name=name, input={}),
                *(
                    frame(
                        type="content_block_delta",
                        index=0,
                        delta={"type": "input_json_delta", "partial_json": value},
                    )
                    for value in parts
                ),
                claude_stop(0),
                claude_reason("tool_use"),
                CLAUDE_END,
            )
        return sse(
            chat(
                tool_calls=[
                    {"id": name, "index": 0, "type": "function", "function": {"name": name, "arguments": ""}}
                ]
            ),
            *(chat(tool_calls=[{"index": 0, "function": {"arguments": value}}]) for value in parts),
            chat(reason="tool_calls"),
            USAGE,
            DONE,
        )

    with local_client(db, transport=httpx.MockTransport(respond)) as client:
        if provider != "deepseek":
            configure(client, provider)
        path = create(
            client,
            request_data(
                intent="edit", provider=provider, selected_files=["range_parser.py"], allow_selected=True
            ),
        )
        run = await_run(client, path, "completed")
        assert len(calls) == 2 and run["patch"]["status"] == "pending"
        assert "old_text" not in str(run) and run["answer"] == "明确返回值类型"
        assert [r["actions"][0]["tool"] for r in run["rounds"]] == ["read_file", "propose_patch"]
        assert client.app.state.store.live_answer() is None
        (change,) = client.get(path + "/patch").json()["files"]
        assert "-> list[int]" in change["after"]
        assert change["before"].encode() == (client.test_root / "range_parser.py").read_bytes()

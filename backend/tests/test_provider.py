import json
from shutil import copyfile
from threading import Event

import httpx
import pytest
from codepilot import PROJECT, ROOT
from codepilot.providers import API_URL, DeepSeekModel
from codepilot.tools import FILES, Practice, TaskFailure
from conftest import approve, await_run, create, local_client, pending_endpoint, request_data

KEY = "fixture-credential-only"


def reply(content="", calls=None):
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": content, "tool_calls": calls, "reasoning_content": "not-for-export"}}
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10},
        },
    )


def call(index, name, **arguments):
    return {
        "id": f"call_{index}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def test_boundaries_privacy_and_rejection(db):
    requests = []

    def provider(req):
        assert str(req.url) == API_URL
        assert req.headers["authorization"] == "Bearer " + KEY
        data = json.loads(req.content)
        requests.append(data)
        if len(requests) == 1:
            return reply(
                calls=[
                    call(1, "read_file", file="range_parser.py"),
                    call(2, "read_file", file="test_range_parser.py"),
                ]
            )
        return reply("已读取测试用例。")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as client:
        assert (
            client.post("/api/runs", json={**request_data("deepseek"), "consent": False}).status_code == 422
        )
        assert not requests
        path = create(client, request_data("deepseek"))
        first = await_run(client, path)
        assert not any("def " in str(m) for m in requests[0]["messages"])
        assert len(requests) == 1 and first["rounds"][0]["usage"] == {"prompt": 50, "completion": 10}
        client.post(
            pending_endpoint(path, first), json={"allow": False, "feedback": "跳过实现"}
        ).raise_for_status()
        second = await_run(client, path, revision=first["revision"])
        approve(client, path, second)
        final = await_run(client, path, "completed")
        assert "跳过实现" in str(requests[1]) and "def test_" in str(requests[1])
        assert "def parse_ranges" not in str(requests) and "not-for-export" not in str(requests)
        assert KEY not in str(final) and final["answer"] == "已读取测试用例。"
        assert not any("extra" in m for m in requests[1]["messages"])
    assert KEY.encode() not in db.read_bytes()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx.Response(401, text=KEY), "HTTP 401"),
        (reply(calls=[call(1, "read_file", file="../x")]), "已在执行前拦截"),
        (reply(content=KEY), "安全展示"),
        (httpx.Response(200, text="bad data"), "格式"),
    ],
)
def test_fail_closed(db, failure, expected):
    with local_client(db, key=KEY, transport=httpx.MockTransport(lambda req: failure)) as client:
        path = create(client, request_data("deepseek"))
        failed = await_run(client, path, "failed")
        assert KEY not in str(failed) and expected in failed["error"]
        assert failed["rounds"][0]["actions"] == []
        assert not any(e["kind"] == "action.executed" for e in client.get(path + "/events").json())


def test_file_replaced_while_waiting_is_never_sent(tmp_path, db):
    for name in FILES:
        copyfile(ROOT / PROJECT / name, tmp_path / name)
    requests = []

    def provider(req):
        requests.append(json.loads(req.content))
        return reply(calls=[call(1, "read_file", file="range_parser.py")])

    with local_client(
        db, key=KEY, project=Practice(tmp_path), transport=httpx.MockTransport(provider)
    ) as client:
        path = create(client, request_data("deepseek"))
        first = await_run(client, path)
        (tmp_path / "range_parser.py").write_text("unreviewed replacement", encoding="utf-8")
        approve(client, path, first)
        final = await_run(client, path, "failed")
        events = client.get(path + "/events").json()
        assert [e["kind"] for e in events] == [
            "run.created",
            "model.requested",
            "model.responded",
            "action.waiting",
            "action.approved",
            "run.failed",
        ]
        op = final["rounds"][0]["actions"][0]
        assert op["status"] == "skipped" and op["result"] is None and op["returncode"] is None
        assert final["error"] == "文件与内置练习样例不一致，已停止读取和发送。"
        assert len(requests) == 1 and "unreviewed replacement" not in str(requests)
        assert "unreviewed replacement" not in str(final)


def test_cancel_discards_late_reply(db):
    started = Event()
    resume = Event()
    finished = Event()

    def slow_provider(req):
        started.set()
        assert resume.wait(3)
        finished.set()
        return reply(calls=[call(1, "list_files")])

    with local_client(db, key=KEY, transport=httpx.MockTransport(slow_provider)) as client:
        path = create(client, request_data("deepseek"))
        assert started.wait(3)
        cancelled = client.post(path + "/cancel", json={}).json()
        resume.set()
        assert finished.wait(3)
        other = create(client)
        await_run(client, other)
        assert client.get(path).json() == cancelled
        assert cancelled["status"] == "cancelled"
        assert client.get(path + "/events").json()[-1]["kind"] == "run.cancelled"


def test_call_budget():
    payloads = []

    def respond(req):
        payloads.append(json.loads(req.content))
        return reply("ok")

    model = DeepSeekModel(KEY, httpx.MockTransport(respond))
    for _ in range(4):
        model.query([])
    with pytest.raises(TaskFailure, match="上限"):
        model.query([])
    assert len(payloads) == 4 and "tools" not in payloads[-1] and "tools" in payloads[0]

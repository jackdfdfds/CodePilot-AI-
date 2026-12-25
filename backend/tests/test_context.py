import json
from threading import Event

import httpx
import pytest
from codepilot.providers import DeepSeekModel
from codepilot.tools import TaskFailure
from conftest import approve, await_run, create, local_client, pending_endpoint, request_data
from test_provider import KEY, call, reply


def policy(strategy="compact"):
    return {"strategy": strategy, "window": 1024, "threshold": 70, "keep_ratio": 40}


def test_comparison_is_offline_without_accessing_workspace(client, monkeypatch):
    from codepilot.comparison import compare
    from codepilot.tools import Practice

    compare.cache_clear()
    monkeypatch.setattr(Practice, "observe", lambda *_: pytest.fail("comparison read a workspace file"))
    start = client.get("/api/bootstrap").json()
    data = client.get("/api/context/comparison").json()
    assert [v["context"]["effect"] for v in data] == ["none", "truncate", "compact"]
    assert [v["requests"] for v in data] == [3, 3, 4]
    assert len({v["context"]["before"] for v in data}) == 1
    assert data[-1]["summary"] and "def parse_ranges" not in str(data)
    assert start == client.get("/api/bootstrap").json()


def expensive(*calls):
    obj = json.loads(reply(calls=list(calls)).content)
    obj["usage"] = {"prompt_tokens": 61000, "completion_tokens": 100}
    return httpx.Response(200, json=obj)


def test_real_usage_triggers_original_compact_and_keeps_the_log(db):
    payloads = []

    def provider(req):
        body = json.loads(req.content)
        payloads.append(body)
        if len(payloads) == 1:
            return expensive(call(1, "read_file", file="range_parser.py"))
        if len(payloads) == 2:
            return reply("已读取解析器，第 16 行有边界问题。")
        return reply("分析完成。")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as client:
        path = create(client, request_data("deepseek"))
        approve(client, path, await_run(client, path))
        run = await_run(client, path, "completed")
        assert run["context"]["strategy"] == "compact"
        assert [s["kind"] for s in run["rounds"]] == ["analysis", "summary", "analysis"]
        initial, summary, final = run["rounds"]
        assert "def parse_ranges" in initial["actions"][0]["result"]
        assert "第 16 行" in summary["summary"]
        assert summary["usage"] == {"prompt": 50, "completion": 10}
        assert final["context"]["effect"] == "compact"
        assert final["context"]["before"] > 61100 and final["context"]["after"] < 1000
        assert len(payloads) == 3
        assert "tools" not in payloads[1] and "def parse_ranges" in str(payloads[1])
        assert "tools" in payloads[-1] and "def parse_ranges" not in str(payloads[-1])
        assert summary["summary"] in str(payloads[-1])
        assert payloads[0]["messages"][:2] == payloads[-1]["messages"][:2]
        assert "not-for-export" not in str(payloads) and "extra" not in str(payloads)
        assert sum(s["usage"]["prompt"] + s["usage"]["completion"] for s in run["rounds"]) == 61220
        events = [e["kind"] for e in client.get(path + "/events").json()]
        assert "context.summary_requested" in events and "context.summarized" in events
    with local_client(db) as client:
        assert client.get(path).json() == run


@pytest.mark.parametrize(
    ("strategy", "effect", "count"),
    [("full", "none", 3), ("compact", "compact", 4), ("truncate", "truncate", 3)],
)
def test_offline_selector_does_not_invent_billed_usage(client, strategy, effect, count):
    path = create(client, {**request_data(), "context": policy(strategy)})
    rev = 0
    for _ in range(3):
        waiting = await_run(client, path, revision=rev)
        approve(client, path, waiting)
        rev = waiting["revision"]
    run = await_run(client, path, "completed")
    stats = run["rounds"][-1]["context"]
    assert len(run["rounds"]) == count and stats["effect"] == effect
    assert (stats["before"] > stats["after"]) == (strategy != "full")
    assert all(not s["usage"] for s in run["rounds"])
    assert len([a for step in run["rounds"] for a in step["actions"]]) == 3
    assert "第 16 行" in run["answer"]


@pytest.mark.parametrize("strategy", ["compact", "truncate"])
def test_reserved_last_answer_falls_back_to_whole_turns(db, strategy):
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        if len(payloads) == 1:
            return reply(calls=[call(1, "list_files")])
        if len(payloads) == 2:
            return expensive(
                call(2, "read_file", file="range_parser.py"),
                call(3, "read_file", file="test_range_parser.py"),
            )
        return reply("结束")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as client:
        path = create(
            client,
            {**request_data("deepseek"), "context": {**policy(strategy), "keep_ratio": 10}, "max_calls": 3},
        )
        rev = 0
        for _ in range(3):
            waiting = await_run(client, path, revision=rev)
            approve(client, path, waiting)
            rev = waiting["revision"]
        run = await_run(client, path, "completed")
        assert len(payloads) == 3 and "tools" not in payloads[-1]
        history = payloads[-1]["messages"]
        assert [m["role"] for m in history] == ["system", "user", "assistant", "tool", "tool", "user"]
        assert {c["id"] for c in history[2]["tool_calls"]} == {m["tool_call_id"] for m in history[3:5]}
        assert "call_1" not in str(history)
        assert run["rounds"][-1]["context"]["effect"] == "truncate"
        assert run["rounds"][-1]["context"]["removed_turns"] == 1
        assert "range_parser.py" in run["rounds"][0]["actions"][0]["result"]


def test_rejected_file_remains_blocked_across_summaries(db):
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        if len(payloads) == 1:
            return expensive(call(1, "read_file", file="range_parser.py"))
        if len(payloads) == 2:
            return reply("模型遗漏了审批结果")
        if len(payloads) == 3:
            return reply(calls=[call(2, "read_file", file="range_parser.py")])
        return reply("没有读取")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as client:
        path = create(client, request_data("deepseek"))
        client.post(
            pending_endpoint(path, await_run(client, path)), json={"allow": False, "feedback": "禁止读取实现"}
        ).raise_for_status()
        run = await_run(client, path, "completed")
        assert "禁止读取实现" in str(payloads[2])
        assert "def parse_ranges" not in str(payloads)
        assert run["rounds"][2]["actions"][0]["status"] == "rejected"
        assert not any(e["kind"] == "action.executed" for e in client.get(path + "/events").json())


def test_summary_cannot_call_tools_or_bypass_shared_budget():
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        return reply(calls=[call(1, "list_files")])

    model = DeepSeekModel(KEY, httpx.MockTransport(provider))
    with pytest.raises(TaskFailure, match="工具"):
        model.query_text([])
    model.query([])
    model.query([])
    with pytest.raises(TaskFailure, match="上限"):
        model.query_text([])
    assert len(payloads) == 3 and "tools" not in payloads[0]


def test_cancel_mid_summary_never_dispatches_next_request(db):
    started, release, finished = Event(), Event(), Event()
    attempts = []

    def provider(req):
        attempts.append(req)
        if len(attempts) == 1:
            return expensive(call(1, "list_files"))
        started.set()
        release.wait(3)
        finished.set()
        return reply("取消后到达的摘要")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as client:
        path = create(client, request_data("deepseek"))
        approve(client, path, await_run(client, path))
        assert started.wait(3)
        cancelled = client.post(path + "/cancel", json={}).json()
        release.set()
        assert finished.wait(3)
        other = create(client)
        await_run(client, other)
        assert client.get(path).json() == cancelled
        assert len(attempts) == 2 and "取消后到达" not in str(cancelled)


@pytest.mark.parametrize(
    "patch",
    [
        {"context": {"strategy": "anything"}},
        {"context": {"threshold": 0}},
        {"context": {"window": 65537}},
        {"context": {"strategy": "truncate", "threshold": 45, "keep_ratio": 50}},
        {"max_calls": 13},
    ],
)
def test_policy_validation(client, patch):
    assert client.post("/api/runs", json={**request_data(), **patch}).status_code == 422


def test_missing_provider_usage_uses_estimate_only_to_select_input(db):
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        if len(payloads) == 1:
            response = reply(
                calls=[
                    call(1, "read_file", file="range_parser.py"),
                    call(2, "read_file", file="test_range_parser.py"),
                ]
            )
        elif len(payloads) == 2:
            response = reply("已检查两个文件。")
        else:
            response = reply("处理完成。")
        raw = json.loads(response.content)
        del raw["usage"]
        return httpx.Response(200, json=raw)

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as cli:
        path = create(cli, {**request_data("deepseek"), "context": policy()})
        first = await_run(cli, path)
        approve(cli, path, first)
        approve(cli, path, await_run(cli, path, revision=first["revision"]))
        run = await_run(cli, path, "completed")
        assert [s["kind"] for s in run["rounds"]] == ["analysis", "summary", "analysis"]
        assert run["rounds"][-1]["context"]["effect"] == "compact"
        assert all(s["usage"] is None for s in run["rounds"])
        assert "extra" not in str(payloads) and "total_tokens" not in str(payloads)


def test_over_capacity_full_stops_before_dispatch(db):
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        raw = json.loads(reply(calls=[call(1, "list_files")]).content)
        raw["usage"] = {"prompt_tokens": 64000, "completion_tokens": 900}
        return httpx.Response(200, json=raw)

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as cli:
        path = create(cli, {**request_data("deepseek"), "context": policy("full")})
        approve(cli, path, await_run(cli, path))
        run = await_run(cli, path, "failed")
        assert len(payloads) == 1 and "超出模型容量" in run["error"]
        assert run["rounds"][0]["actions"][0]["status"] == "done"


def test_back_to_back_compactions_reuse_summary_and_respect_budget(db):
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        return {
            1: expensive(call(1, "list_files")),
            2: reply("第一份摘要"),
            3: expensive(call(2, "read_file", file="range_parser.py")),
            4: reply("第二份摘要"),
            5: reply("任务完成"),
        }[len(payloads)]

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as cli:
        path = create(cli, {**request_data("deepseek"), "max_calls": 5})
        first = await_run(cli, path)
        approve(cli, path, first)
        approve(cli, path, await_run(cli, path, revision=first["revision"]))
        run = await_run(cli, path, "completed")
        assert [s["number"] for s in run["rounds"]] == [1, 2, 3, 4, 5]
        assert [s["summary"] for s in run["rounds"] if s["summary"]] == ["第一份摘要", "第二份摘要"]
        assert "第一份摘要" in str(payloads[3]) and "def parse_ranges" in str(payloads[3])
        assert "第二份摘要" in str(payloads[4]) and "第一份摘要" not in str(payloads[4])
        assert "def parse_ranges" not in str(payloads[4])
        assert [i for i, payload in enumerate(payloads, 1) if "tools" in payload] == [1, 3]
        assert "def parse_ranges" in run["rounds"][2]["actions"][0]["result"]

"""Current intent, retained reads and budget boundaries for edit guidance."""

import json

import httpx
import pytest
from bench.live_multifile import ArchivedAgent
from bench.multifile_cases import CASES
from bench.multifile_metrics import prompt
from codepilot.agent import EMPTY_SEARCH_HINT
from codepilot.iterator_checks import SLICE_CHECK, WINDOW_CHECK
from codepilot.numeric_checks import NUMERIC_CHECK
from conftest import FILES, await_run, create, local_client, pending_endpoint, request_data
from test_iterator_checks import SLICE, WINDOW
from test_local_checks import inspect, window
from test_numeric_checks import SOURCE
from test_provider import call, reply

TOPICS = [
    ("修复负步长切片", "reverse slicing", SLICE, SLICE_CHECK),
    ("输入为空时不要补齐", "preserve empty input", WINDOW, WINDOW_CHECK),
    ("非有限浮点数回退", "Handle NaN and -inf", SOURCE, NUMERIC_CHECK),
]


@pytest.mark.parametrize("goal,english,code,note", TOPICS, ids=["slice", "window", "numeric"])
def test_goal_and_retained_code_are_both_required(goal, english, code, note):
    other = window("def f(): return 123")
    page = window(code, start=100)
    assert inspect(page, goal=goal) == note
    assert inspect(page, window(code, start=220), goal=english) == note
    assert not inspect(other, goal=goal)
    assert not inspect(page, goal="打印 info、financial 和 banana")
    assert not inspect(page, goal=goal + "\n\n当前问题\n解释参数")
    assert not inspect(page, goal="解释参数\n已拒绝的操作，" + goal)
    assert not inspect(page, goal=goal, clip=True)
    assert not inspect(page, goal=goal, exclude=True)
    assert not inspect(page, *([other] * 8), goal=goal)
    all_code = window("\n".join([SLICE, WINDOW, SOURCE]))
    assert inspect(all_code, goal=goal) == note


@pytest.mark.parametrize("fragment", ["    # def f():\n    return (", "async def pending(\n", "def foo ("])
def test_unparseable_view_without_a_recognizable_header_does_not_abort_the_request(fragment):
    assert not inspect(window(fragment), goal="检查切片")
    assert inspect(window(SLICE), window(fragment, 250), goal="检查切片") == SLICE_CHECK


@pytest.mark.parametrize("goal,english,code,note", TOPICS, ids=["slice", "window", "numeric"])
@pytest.mark.parametrize("intent", ["ask", "auto", "edit"])
def test_advice_is_optional_and_only_in_edit_capable_requests(db, goal, english, code, note, intent):
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        if len(sent) == 1:
            return reply(calls=[call(1, "read_file", file="view.py", start_line=2)])
        return reply("已检查。")

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        client.test_root.mkdir(parents=True)
        (client.test_root / "view.py").write_text("# private-prefix\n" + code, "utf8")
        req = request_data(goal=goal, allow_project=True, intent=intent, max_calls=3)
        run = await_run(client, create(client, req), "completed")
    assert len(sent) == len(run["rounds"]) == 2 and not run["patch"]
    assert note not in str(sent[0]) and "private-prefix" not in str(sent)
    assert (note in str(sent[1])) is (intent != "ask")
    if intent == "auto":
        assert "仅在本轮明确要求实际改动" in str(sent[1])


def search(i=1, query="absent_name"):
    return call(i, "search_code", query=query, mode="exact")


def test_first_miss_does_not_end_or_force_an_auto_task_or_override_retry_controls(db):
    case = next(c for c in CASES if c.id == "invoice")
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        n = len(sent)
        if n <= 3:
            return reply(calls=[search(n, case.legacy)])
        return reply("按要求停止查找。")

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        for name, data in case.tree().items():
            path = client.test_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        req = request_data(goal=prompt(case, "runbook"), allow_project=True, intent="auto", max_calls=8)
        url = create(client, req)
        run = await_run(client, url)
        assert len(sent) == 3
        assert run["rounds"][1]["progress"]["kind"] == "warning"
        assert run["rounds"][2]["progress"]["kind"] == "pause"
        client.post(url + "/progress", json={"round_number": 3, "choice": "answer"}).raise_for_status()
        run = await_run(client, url, "completed")
    assert run["exit_status"] == "Answered" and not run["patch"]
    assert [EMPTY_SEARCH_HINT in str(r) for r in sent] == [False, True, False, False]
    assert "仅在本轮明确要求实际改动" in str(sent[1]) and "tools" not in sent[-1]
    assert len(sent) == len(run["rounds"]) == 4


@pytest.mark.parametrize(
    "intent,limit,ops,expect",
    [
        ("auto", 4, [search()], True),
        ("edit", 3, [search(), search(2, "another_miss")], True),
        ("auto", 3, [search()], True),
        ("ask", 8, [search()], False),
        ("auto", 8, [search(), search(2, "parse_ranges")], False),
        ("auto", 8, [search(), call(2, "read_file", file=FILES[0])], False),
        ("auto", 8, [call(1, "list_files")], False),
    ],
)
def test_only_empty_search_batches_with_remaining_lookup_budget_get_advice(db, intent, limit, ops, expect):
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        return reply(calls=ops) if len(sent) == 1 else reply("已说明查询结果。")

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        req = request_data(allow_project=True, intent=intent, max_calls=limit)
        run = await_run(client, create(client, req), "completed")
    assert len(sent) == 2 and not run["patch"]
    assert EMPTY_SEARCH_HINT not in str(sent[0])
    assert (EMPTY_SEARCH_HINT in str(sent[1])) is expect


@pytest.mark.parametrize("archived", [False, True])
def test_rejected_search_and_frozen_trials_receive_no_empty_search_advice(db, archived):
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        return reply(calls=[search()]) if len(sent) == 1 else reply("已停止。")

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        if archived:
            client.app.state.runner.agent_type = ArchivedAgent
        url = create(client, request_data(allow_project=archived, intent="auto", max_calls=8))
        if not archived:
            step = await_run(client, url)
            client.post(pending_endpoint(url, step), json={"allow": False}).raise_for_status()
        run = await_run(client, url, "completed")
    assert len(sent) == 2 and not run["patch"]
    assert run["rounds"][0]["actions"][0]["report"]["outcome"] == ("empty" if archived else "denied")
    assert EMPTY_SEARCH_HINT not in str(sent)

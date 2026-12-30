"""Consecutive tool rounds, not provider spelling, raw stdout or approval prompts, define a retry."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from codepilot.progress import ProgressTracker, recorded_test, report
from codepilot.schema import Run, ToolReport
from codepilot.workspaces import LocalProject
from conftest import (
    FILES,
    approve,
    await_run,
    create,
    local_client,
    pending_endpoint,
    request_data,
)
from test_catalog import claude, configure
from test_context import expensive
from test_patches import prepare, submit
from test_provider import call, reply


@pytest.mark.parametrize("case", ["analysis", "repair"])
def test_recorded_trajectories(case):
    # Distinct raw outputs were mapped to opaque local labels before hashing.
    # Format errors and the final submission have no executable observation.
    raw = json.loads(Path(__file__).with_name("fixtures").joinpath("progress.json").read_text("utf-8"))
    rounds = [[ToolReport.model_validate(entry) for entry in step] for step in raw[case]]
    tracker = ProgressTracker()
    actual = {i: notice.kind for i, items in enumerate(rounds, 1) if (notice := tracker.check(items))}
    if case == "analysis":
        assert len(rounds) == 8 and sum(map(len, rounds)) == 9
        assert actual == {7: "warning", 8: "recovered"}
    else:
        assert len(rounds) == 6 and not rounds[2] and rounds[3][0].outcome == "changed"
        assert rounds[0][0].target == rounds[4][0].target
        assert rounds[0][0].version != rounds[4][0].version and not actual


def observed(project, tool, **arguments):
    op = project.plan(tool, arguments)
    text = project.observe(op)
    assert op.report and op.report.version == project.version
    return op.report, text


def test_normalization_uses_actual_results_not_statistics_or_requested_end(project):
    a, text = observed(project, "search_code", query=" Absent ")
    b, _ = observed(project, "search_code", query="ABSENT", path="./")
    assert a == b and a.outcome == "empty" and "已检查 2 个文件" in text
    c, _ = observed(project, "search_code", query="parse_ranges")
    assert c.outcome == "data" and c.summary == "匹配 2 个文件"
    first, _ = observed(project, "read_file", file="./" + FILES[0], end_line=2)
    second, _ = observed(project, "read_file", file="source/" + FILES[0], end_line=300)
    assert first == second and first.target == FILES[0] + ":1-2"
    assert "def parse_ranges" not in first.model_dump_json()
    last, _ = observed(project, "read_file", file=FILES[0], start_line=2)
    eof, _ = observed(project, "read_file", file=FILES[0], start_line=3)
    assert last.target != first.target and eof.outcome == "empty"
    tracker = ProgressTracker()
    for op in (first, last, eof, c, a):
        assert tracker.check([op]) is None
    assert tracker.check([b]).kind == "warning"
    assert tracker.check([a]).kind == "pause"
    assert tracker.check([c]).kind == "recovered"
    project.exclude(FILES[0])
    project.exclude(FILES[1])
    empty, msg = observed(project, "list_files")
    assert msg and empty.outcome == "empty"


def test_identical_contents_at_different_locations_and_after_edits(project):
    base, _ = observed(project, "list_files")
    (project.root / FILES[0]).write_text("changed\n", encoding="utf-8")
    changed, _ = observed(LocalProject(project.root, "source", ""), "list_files")
    assert base.fingerprint == changed.fingerprint and base.version != changed.version
    tracker = ProgressTracker()
    assert not tracker.check([base])
    assert not tracker.check([changed])
    a = report("read_file", "a.py:1-1", "v1", "data", "返回 1 行", "same text")
    b = report("read_file", "b.py:1-1", "v1", "data", "返回 1 行", "same text")
    assert not tracker.check([a])
    assert not tracker.check([b])
    assert not ProgressTracker().check([b])


def test_batch_is_one_attempt_and_new_information_takes_precedence(project):
    a, _ = observed(project, "list_files")
    b, _ = observed(project, "read_file", file=FILES[0])
    c, _ = observed(project, "read_file", file=FILES[1])
    tracker = ProgressTracker()
    assert not tracker.check([a, a, a])
    assert not tracker.check([a, b])
    assert tracker.check([b, a]).kind == "warning"
    assert not tracker.check([])
    assert tracker.check([a, b, c]).kind == "recovered"
    assert tracker.check([c]).kind == "warning"
    assert tracker.check([c, c]).count == 3


def test_test_conditions_and_real_changes_reset_even_when_output_is_empty():
    tracker = ProgressTracker()

    def result(version, conditions, rc=0):
        return recorded_test("unittest", version, conditions=conditions, returncode=rc, output="")

    assert result("v1", "all").outcome == "data"
    assert not tracker.check([result("v1", "all")])
    assert not tracker.check([result("v1", "focused")])
    assert not tracker.check([result("v2", "focused")])
    assert not tracker.check([result("v2", "focused", 1)])
    assert tracker.check([result("v2", "focused", 1)]).kind == "warning"
    write = report("propose_patch", FILES[0], "v3", "changed", "已写入副本", "")
    assert tracker.check([write]).kind == "recovered"
    assert not tracker.check([write])
    assert not tracker.check([result("v3", "focused", 1)])


def test_proposal_and_local_review_share_a_version_without_touching_the_project(client):
    root = prepare(client)
    before = (root / FILES[0]).read_bytes()
    path, run = submit(client)
    change = run["rounds"][-1]["actions"][0]["report"]
    diff = client.get(path + "/patch").json()["report"]
    assert change["outcome"] == "changed" and change["operation"] == "propose_patch"
    assert diff["operation"] == "view_diff" and diff["outcome"] == "data"
    assert change["target"] == diff["target"]
    assert change["version"] == diff["version"] != run["snapshot_version"]
    assert "range(start" not in str(diff) and (root / FILES[0]).read_bytes() == before
    (root / FILES[0]).write_bytes(b"personal changes")
    conflict = client.get(path + "/patch").json()["report"]
    assert conflict["fingerprint"] != diff["fingerprint"] and "1 个冲突" in conflict["summary"]
    assert "personal changes" not in str(conflict)


def repeat(i):
    return call(i, "search_code", query="missing" if i % 2 else "MISSING", path="./" if i % 2 else "")


def scenario(db, requests, responses):
    def provider(req):
        requests.append(json.loads(req.content))
        return responses[len(requests) - 1]

    return local_client(db, transport=httpx.MockTransport(provider))


def repeats(n=3):
    return [reply(calls=[repeat(i)]) for i in range(n)]


def choose(client, path, number=3, choice="answer"):
    return client.post(path + "/progress", json={"round_number": number, "choice": choice})


def progress_events(client, path):
    return [e["kind"] for e in client.get(path + "/events").json() if e["kind"].startswith("progress.")]


def test_warning_reaches_next_request_once_and_different_query_recovers_without_pausing(db):
    requests = []
    responses = [*repeats(2), reply(calls=[call(3, "read_file", file=FILES[0])]), reply("查到了。")]
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(allow_project=True))
        run = await_run(client, path, "completed")
        assert progress_events(client, path) == ["progress.warned", "progress.recovered"]
        assert [s["progress"] and s["progress"]["kind"] for s in run["rounds"]] == [
            None,
            "warning",
            "recovered",
            None,
        ]
        assert "不要重复" in requests[2]["messages"][-1]["content"]
        assert all("不要重复" not in str(requests[i]) for i in (0, 1, 3))
        assert "fingerprint" not in str(requests) and run["snapshot_version"] not in str(requests)
        assert all("propose_patch" not in str(body) for body in requests)


def test_pause_stops_provider_and_concurrent_answer_is_idempotent(db):
    requests = []
    with scenario(db, requests, [*repeats(), reply("证据不足。")]) as client:
        path = create(client, request_data(allow_project=True))
        run = await_run(client, path)
        assert len(requests) == 3 and run["rounds"][-1]["progress"]["kind"] == "pause"
        assert all(a["status"] == "done" for s in run["rounds"] for a in s["actions"])
        assert choose(client, path, 2).status_code == 409
        assert choose(client, path, 3, "continue").status_code == 409
        assert choose(client, path, 3, "grant").status_code == 422
        assert choose(client, path, "3").status_code == 422
        assert client.get(path).json() == run and len(requests) == 3
        with ThreadPoolExecutor(max_workers=4) as pool:
            assert all(r.status_code == 200 for r in pool.map(lambda _: choose(client, path), range(4)))
        done = await_run(client, path, "completed")
        assert len(requests) == 4 and "tools" not in requests[-1]
        assert "用户选择直接回答" in requests[-1]["messages"][-1]["content"]
        assert choose(client, path).json() == done
        assert choose(client, path, 3, "continue").status_code == 409
        assert progress_events(client, path) == ["progress.warned", "progress.paused", "progress.answered"]
    with local_client(db) as client:
        assert client.get(path).json() == done
        assert choose(client, path).json() == done


def test_old_choice_cannot_release_a_later_pause_or_increase_budget(db):
    requests = []
    with scenario(db, requests, [*repeats(4), reply("结束")]) as client:
        path = create(client, request_data(allow_project=True, max_calls=6))
        one = await_run(client, path)
        choose(client, path, 3, "continue").raise_for_status()
        two = await_run(client, path, revision=one["revision"])
        assert two["rounds"][-1]["progress"]["count"] == len(requests) == 4
        assert choose(client, path, 3, "continue").json() == two
        assert choose(client, path, 3, "answer").status_code == 409
        assert client.get(path).json() == two
        choose(client, path, 4).raise_for_status()
        final = await_run(client, path, "completed")
        assert len(requests) == 5 and final["max_calls"] == 6
        assert "tools" not in requests[-1] and len(progress_events(client, path)) == 5


@pytest.mark.parametrize("close", [False, True])
def test_paused_cancel_and_restart_do_not_dispatch_more_requests(db, close):
    requests = []
    with scenario(db, requests, repeats()) as client:
        path = create(client, request_data(allow_project=True, max_calls=6))
        await_run(client, path)
        if not close:
            assert client.post(path + "/cancel", json={}).json()["status"] == "cancelled"
    with scenario(db, requests, []) as client:
        final = client.get(path).json()
        assert final["status"] == ("failed" if close else "cancelled")
        assert choose(client, path).status_code == 409
        assert len(requests) == 3


def test_continue_is_not_an_approval_and_cannot_reverse_a_denial(db):
    requests = []
    read = call(1, "read_file", file=FILES[0])
    responses = [reply(calls=[read]) for _ in range(3)]
    responses += [reply(calls=[read, call(2, "read_file", file=FILES[1])]), reply("只查看了测试。")]
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(max_calls=6))
        waiting = await_run(client, path)
        assert choose(client, path, 1).status_code == 409
        first = pending_endpoint(path, waiting)
        deny = {"allow": False, "feedback": "不要读取实现"}
        client.post(first, json=deny).raise_for_status()
        pause = await_run(client, path, revision=waiting["revision"])
        assert len(requests) == 3 and pause["rounds"][-1]["progress"]["kind"] == "pause"
        assert all(s["actions"][0]["report"]["outcome"] == "denied" for s in pause["rounds"])
        assert client.post(first, json=deny).json() == pause
        assert client.post(first, json={"allow": True, "allow_for_run": True}).status_code == 409
        choose(client, path, 3, "continue").raise_for_status()
        new = await_run(client, path, revision=pause["revision"])
        assert new["rounds"][-1]["actions"][0]["status"] == "rejected"
        assert new["rounds"][-1]["actions"][1]["file"] == FILES[1]
        assert not new["read_grant_id"]
        assert choose(client, path, 3, "continue").json() == new
        approve(client, path, new)
        await_run(client, path, "completed")
        assert "def parse_ranges" not in str(requests) and "def test_range" in str(requests)


def test_summary_cannot_hide_warning_or_consume_the_direct_answer(db):
    requests = []
    responses = [
        *repeats(1),
        expensive(repeat(2)),
        reply("没有保留查询目标的摘要。"),
        expensive(repeat(4)),
        reply("未定位。"),
    ]
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(allow_project=True, max_calls=8))
        run = await_run(client, path)
        assert len(requests) == 4 and run["rounds"][2]["kind"] == "summary"
        assert "不要重复" not in str(requests[2]) and "tools" not in requests[2]
        hint = requests[3]["messages"][-1]["content"]
        assert "不要重复" in hint and "missing" in hint
        assert run["rounds"][-1]["progress"]["count"] == 3
        assert choose(client, path, 3).status_code == 409
        choose(client, path, 4).raise_for_status()
        done = await_run(client, path, "completed")
        assert len(requests) == 5 and "tools" not in requests[-1]
        assert done["rounds"][-1]["kind"] == "analysis"
        assert "按选择直接回答" in done["rounds"][-1]["context"]["detail"]


def test_continue_retains_the_last_lookup_and_answer_in_compact_mode(db):
    requests = []
    responses = [*repeats(2), expensive(repeat(3)), reply(calls=[call(4, "list_files")]), reply("查到了")]
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(allow_project=True, max_calls=5))
        await_run(client, path)
        choose(client, path, 3, "continue").raise_for_status()
        run = await_run(client, path, "completed")
        assert len(requests) == 5 and "tools" in requests[3] and "tools" not in requests[4]
        assert run["rounds"][3]["progress"]["kind"] == "recovered"
        assert "不要重复" not in str(requests[4])


@pytest.mark.parametrize("intent", ["edit", "auto"])
@pytest.mark.parametrize("choice", ["continue", "answer", "bad_answer"])
def test_last_edit_request_only_permits_a_proposal_if_requested(db, choice, intent):
    requests = []
    responses = [reply(calls=[call(i, "read_file", file=FILES[0])]) for i in range(3)]
    proposal = call(
        4,
        "propose_patch",
        summary="修改副本中的范围。",
        changes=[{"file": FILES[0], "operation": "replace", "old_text": "n + 1", "new_text": "n + 2"}],
    )
    responses.append(reply("停止修改。") if choice == "answer" else reply(calls=[proposal]))
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(intent=intent, allow_project=True))
        await_run(client, path)
        choose(client, path, 3, "continue" if choice == "continue" else "answer").raise_for_status()
        done = await_run(client, path, "failed" if choice == "bad_answer" else "completed")
        assert len(requests) == 4 and "n + 1" in (client.test_root / FILES[0]).read_text()
        if choice == "continue":
            assert [t["function"]["name"] for t in requests[-1]["tools"]] == ["propose_patch"]
            assert done["patch"]["status"] == "pending"
            assert done["rounds"][-1]["progress"]["kind"] == "recovered"
        else:
            assert "tools" not in requests[-1] and not done["patch"]
            assert client.get(path + "/patch").status_code == 404


@pytest.mark.parametrize("provider", ["deepseek", "openai", "anthropic", "qwen", "zhipu", "kimi"])
def test_corrective_hint_preserves_each_provider_tool_protocol(db, provider):
    requests = []
    if provider == "anthropic":
        responses = [
            claude(
                {
                    "type": "tool_use",
                    "id": f"lookup{i}",
                    "name": "search_code",
                    "input": {"query": "missing"},
                },
                reason="tool_use",
            )
            for i in range(3)
        ] + [claude({"type": "text", "text": "未找到。"})]
    else:
        responses = [*repeats(), reply("未找到。")]
    with scenario(db, requests, responses) as client:
        if provider != "deepseek":
            configure(client, provider)
        path = create(client, request_data(provider=provider, allow_project=True, max_calls=6))
        await_run(client, path)
        choose(client, path).raise_for_status()
        done = await_run(client, path, "completed")
        assert done["answer"] == "未找到。" and "not-for-export" not in str(done)
        assert "tools" not in requests[-1] and len(requests) == 4
        history = requests[2]["messages"]
        if provider == "anthropic":
            blocks = history[-1]["content"]
            assert [block["type"] for block in blocks] == ["tool_result", "text"]
            assert blocks[0]["tool_use_id"] == "lookup1" and "不要重复" in blocks[1]["text"]
        else:
            assert [m["role"] for m in history[-2:]] == ["tool", "user"]
            assert "不要重复" in history[-1]["content"]
            assert ("not-for-export" in str(history)) == (provider == "kimi")


def test_failed_lookup_without_valid_arguments_does_not_persist_raw_data(db):
    requests = []
    invalid = call(1, "read_file", file="ignored", unexpected="do-not-keep")
    with scenario(db, requests, [reply(calls=[invalid]) for _ in range(3)] + [reply("无法读取。")]) as client:
        path = create(client)
        run = await_run(client, path)
        assert len(requests) == 3 and "do-not-keep" not in str(run) + str(requests)
        assert all(s["actions"][0]["report"]["outcome"] == "error" for s in run["rounds"])
        choose(client, path).raise_for_status()
        done = await_run(client, path, "completed")
        assert not done["read_grant_id"] and not done["allow_project"]


def test_old_task_without_observations_remains_readable(client):
    path = create(client, request_data(allow_project=True))
    legacy = await_run(client, path, "completed")
    legacy.pop("snapshot_version")
    for step in legacy["rounds"]:
        step.pop("progress")
        for op in step["actions"]:
            op.pop("report")
    run = Run.model_validate(legacy)
    assert run.rounds[0].progress is None and run.rounds[0].actions[0].report is None


@pytest.mark.parametrize("intent", ["ask", "edit"])
@pytest.mark.parametrize("tool", ["view_diff", "run_tests", "shell"])
def test_observation_types_are_not_model_capabilities(db, intent, tool):
    requests = []
    with scenario(db, requests, [reply(calls=[call(1, tool)])]) as client:
        path = create(client, request_data(intent=intent, allow_project=True))
        failed = await_run(client, path, "failed")
        exposed = {t["function"]["name"] for t in requests[0]["tools"]}
        assert exposed == {"list_files", "search_code", "read_file"} | (
            {"propose_patch"} if intent == "edit" else set()
        )
        assert len(requests) == 1 and not failed["rounds"][0]["actions"] and not failed["patch"]


def test_a_changed_file_during_pause_is_not_read_after_continue(db):
    requests = []
    with scenario(db, requests, [*repeats(), reply(calls=[call(4, "read_file", file=FILES[0])])]) as client:
        path = create(client, request_data(allow_selected=True, selected_files=[FILES[0]], max_calls=6))
        await_run(client, path)
        (client.test_root / FILES[0]).write_text("unreviewed replacement", encoding="utf-8")
        choose(client, path, 3, "continue").raise_for_status()
        failed = await_run(client, path, "failed")
        op = failed["rounds"][-1]["actions"][0]
        assert op["status"] == "skipped" and op["report"]["outcome"] == "error"
        assert op["result"] is None and len(requests) == 4
        assert "unreviewed replacement" not in str(requests) + str(failed)


def test_repeated_patch_mismatch_can_be_corrected_by_a_valid_proposal(db):
    requests = []

    def proposal(index, old):
        return reply(
            calls=[
                call(
                    index,
                    "propose_patch",
                    summary="调整边界。",
                    changes=[
                        {"operation": "replace", "file": FILES[0], "old_text": old, "new_text": "n + 2"}
                    ],
                )
            ]
        )

    responses = [
        reply(calls=[call(1, "read_file", file=FILES[0])]),
        proposal(2, "absent-text"),
        proposal(3, "absent-text"),
        proposal(4, "n + 1"),
    ]
    with scenario(db, requests, responses) as client:
        path = create(client, request_data(intent="edit", allow_project=True))
        task = await_run(client, path, "completed")
        assert task["patch"]["status"] == "pending"
        assert task["rounds"][2]["progress"]["kind"] == "warning"
        assert task["rounds"][1]["actions"][0]["report"]["target"] == FILES[0]
        assert task["rounds"][3]["progress"]["kind"] == "recovered"
        assert "absent-text" not in str(task)

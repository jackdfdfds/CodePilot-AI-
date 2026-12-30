"""An oversized valid read batch must not authorize a fourth file or spend an extra model call."""

import json
from collections import Counter
from decimal import Decimal

import httpx
import pytest
from bench.audit_multifile import (
    CURRENT,
    RECOVERY,
    RECOVERY_STRESS,
    STRESS,
    audit,
    audit_recovery,
    audit_trace,
    compare_recovery,
    matched_outcomes,
    paired_table,
)
from bench.deepseek_usage import read_usage
from bench.live_multifile import RECOVERY_SHA256, STRESS_SHA256, PairedMeter, trial
from bench.multifile_cases import CASES, PUBLIC
from bench.multifile_metrics import LIMIT, prompt_digest, schedule, summary
from codepilot.catalog import BY_ID, Target
from codepilot.patches import EditProject
from codepilot.providers import DeepSeekModel, ProviderModel
from codepilot.tools import TaskFailure
from conftest import approve, await_run, create, local_client, pending_endpoint, request_data
from test_context import expensive
from test_live_repairs import response
from test_multifile import baseline
from test_provider import KEY, call, reply


def reads(count=4):
    return [call(i, "read_file", file=f"module{i}.py") for i in range(count)]


def modules(root):
    root.mkdir(parents=True)
    for i in range(7):
        (root / f"module{i}.py").write_text(f"number = {i}\n", encoding="utf8")
    return root


def patch(*indices):
    return call(
        9,
        "propose_patch",
        summary="修复各模块",
        changes=[
            dict(file=f"module{i}.py", operation="replace", old_text=f"number = {i}", new_text="number = 100")
            for i in indices
        ],
    )


def sse(batch):
    events = []
    for index, item in enumerate(batch):
        fn = item["function"]
        for fragment in (
            dict(index=index, id=item["id"], type="function", function=dict(name=fn["name"][:4])),
            dict(index=index, function=dict(name=fn["name"][4:], arguments=fn["arguments"])),
        ):
            events.append(dict(choices=[dict(delta=dict(tool_calls=[fragment]))]))
    events.append(dict(choices=[dict(delta={}, finish_reason="tool_calls")]))
    events.append({**response().json(), "choices": []})
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n",
    )


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("count", [4, 6])
def test_complete_oversized_read_recovers_and_stages_only_seen_files(db, streamed, count):
    requests = []

    def send(req):
        requests.append(json.loads(req.content))
        calls = [reads(count), [call(7, "read_file", file="module3.py")], [patch(0, 3)]][len(requests) - 1]
        return sse(calls) if streamed else reply(calls=calls)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        root = modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=3))
        run = await_run(client, path, "completed")
        first, second, final = run["rounds"]
        assert len(requests) == 3 and run["patch"]["files"] == 2 and run["patch"]["status"] == "pending"
        assert first["usage"]["completion"] == 10 and f"末尾 {count - 3} 项未执行" in first["note"]
        assert not second["note"] and not final["note"]
        assert [op["file"] for op in first["actions"]] == [f"module{i}.py" for i in range(3)]
        wire = requests[1]["messages"]
        assert "含本次还剩 2 次" in wire[-1]["content"] and first["note"] in wire[-1]["content"]
        assert "module3.py" not in str(wire) and "call_3" not in str(wire)
        assert [c["id"] for c in wire[2]["tool_calls"]] == [r["tool_call_id"] for r in wire[3:-1]]
        assert [item["function"]["name"] for item in requests[2]["tools"]] == ["propose_patch"]
        assert first["note"] not in str(requests[2])
        assert (root / "module3.py").read_text(encoding="utf8") == "number = 3\n"


def test_omitted_or_denied_read_cannot_authorize_a_patch(db):
    requests = []

    def send(req):
        requests.append(json.loads(req.content))
        return reply(calls=reads() if len(requests) == 1 else [patch(3)])

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent="edit", max_calls=3))
        step = await_run(client, path)
        client.post(pending_endpoint(path, step), json={"allow": False}).raise_for_status()
        for _ in range(2):
            step = await_run(client, path, revision=step["revision"])
            approve(client, path, step)
        run = await_run(client, path, "failed")
        assert run["patch"] is None and len(requests) == 3
        assert run["rounds"][-1]["usage"] == {"prompt": 50, "completion": 10}
        assert [op["status"] for op in run["rounds"][0]["actions"]] == ["rejected", "done", "done"]
        assert "number = 0" not in str(requests) and "number = 3" not in str(requests)
        assert "末尾 1 项未执行" in str(requests[1])


def test_invalid_metadata_still_billed_and_tool_names_follow_index_order():
    malformed = [
        {"index": [], "function": {"arguments": KEY}},
        {"index": 3, "function": {"name": {"token": KEY}}},
        {"index": 2, "function": {"name": "typed-by-model"}},
        {"index": 1, "function": {"name": "list_files"}},
        {"index": 0, "function": {"name": "read_file"}},
    ]
    counted = read_usage(response(malformed), "peak", inspect_tools=True)
    assert counted["cost_cny"] == "0.00016240"
    assert counted["returned_tools"] == ["other", "read_file", "list_files", "other", "other"]
    assert "typed-by-model" not in str(counted) and KEY not in str(counted)


@pytest.mark.parametrize("reported", [True, False])
def test_last_lookup_shows_reason_and_only_its_own_measurement(db, reported):
    requests = []

    def send(req):
        requests.append(json.loads(req.content))
        if len(requests) < 3:
            return reply(calls=[call(len(requests), "read_file", file=f"module{len(requests)}.py")])
        denied = [call(3, "read_file", file="not-logged.py")]
        if reported:
            return sse(denied)
        data = reply(calls=denied).json()
        del data["usage"]
        return httpx.Response(200, json=data)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=3))
        run = await_run(client, path, "failed")
        assert "最后一次请求仍在查询" in run["error"] and "not-logged" not in str(run)
        assert len(requests) == len(run["rounds"]) == 3 and not run["patch"]
        last = run["rounds"][-1]
        assert not last["actions"] and last["warning"] == run["error"]
        assert last["usage"] == ({"prompt": 100, "completion": 10} if reported else None)
        assert client.get(path).json() == run


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("invalid", ["duplicate", "unknown", "path", "bad_json", "proposal", "seven"])
def test_invalid_suffix_rejects_whole_plan_before_any_access(tmp_path, streamed, invalid):
    project = EditProject(modules(tmp_path / "sample"), "sample", KEY)
    calls = reads(7 if invalid == "seven" else 4)
    if invalid == "duplicate":
        calls[-1]["id"] = calls[0]["id"]
    elif invalid == "unknown":
        calls[-1] = call(3, "unknown")
    elif invalid == "path":
        calls[-1] = call(3, "read_file", file="../outside.py")
    elif invalid == "bad_json":
        calls[-1]["function"]["arguments"] = "{"
    elif invalid == "proposal":
        calls[-1] = patch(0)
    model = DeepSeekModel(
        KEY, httpx.MockTransport(lambda _: sse(calls) if streamed else reply(calls=calls)), project=project
    )
    with pytest.raises(TaskFailure):
        model.query([])
    assert model.count == 1 and not project.originals and not project.seen and project.patch is None


@pytest.mark.parametrize("mode", ["read", "answer", "summary", "last", "kimi"])
def test_recovery_excludes_read_only_final_summary_and_verbatim_continuations(tmp_path, mode):
    project = EditProject(modules(tmp_path / "sample"), "sample", KEY)
    project.editing = mode != "read"
    transport = httpx.MockTransport(lambda _: reply(calls=reads()))
    if mode == "kimi":
        kimi = BY_ID["kimi"]
        model = ProviderModel(Target(kimi, kimi.default, KEY, (KEY,)), transport, project=project)
    else:
        model = DeepSeekModel(KEY, transport, project=project, max_calls=1 if mode == "last" else 4)
    model.answer_only = mode == "answer"
    with pytest.raises(TaskFailure, match="工具调用范围"):
        (model.query_text if mode == "summary" else model.query)([])
    assert model.count == 1 and not project.originals


@pytest.mark.parametrize("intent", ["edit", "auto"])
@pytest.mark.parametrize("limit", [3, 4])
def test_last_lookup_survives_compaction_and_billed_summary_counts_against_budget(db, limit, intent):
    requests = []
    responses = [
        expensive(*reads()),
        *([reply("已检查三个文件。")] if limit == 4 else []),
        reply(calls=[call(5, "read_file", file="module3.py")]),
        reply(calls=[patch(0, 3)]),
    ]

    def send(req):
        requests.append(json.loads(req.content))
        return responses.pop(0)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent=intent, allow_project=True, max_calls=limit))
        run = await_run(client, path, "completed")
        assert len(requests) == limit and run["patch"]["files"] == 2
        if limit == 4:
            assert "tools" not in requests[1] and "含本次还剩" not in str(requests[1])
            assert run["rounds"][1]["kind"] == "summary"
        assert "含本次还剩 2 次" in str(requests[-2]) and "末尾 1 项未执行" in str(requests[-2])


@pytest.mark.parametrize(
    ("experiment", "digest", "size"),
    [("recovery", RECOVERY_SHA256, 40), ("recovery-stress", STRESS_SHA256, 20)],
)
def test_balanced_schedule_uses_original_tickets_and_strict_request_cap(experiment, digest, size):
    plan = list(schedule(experiment))
    assert len(plan) == size and prompt_digest(experiment) == digest
    assert set(Counter((scenario, arm) for _, scenario, arm in plan[::2]).values()) == {5}
    assert PairedMeter("peak", Decimal(1), experiment=experiment).max_requests == size * LIMIT
    assert all(
        plan[i][:2] == plan[i + 1][:2] and plan[i][2] != plan[i + 1][2] for i in range(0, len(plan), 2)
    )


@pytest.mark.parametrize("streamed", [False, True])
def test_real_protocol_counts_oversize_before_parsing_in_both_arms(tmp_path, streamed):
    case = CASES[0]
    four = [call(i, "read_file", file=f) for i, f in enumerate([*case.files, PUBLIC])]
    rows = []
    for arm in ("before", "after"):
        queue = [sse(four) if streamed else response(four), response()]
        meter = PairedMeter("peak", Decimal(1), send=lambda _, q=queue: q.pop(0), experiment="recovery")
        row = trial(tmp_path / arm, case, "regular", arm, meter, KEY, baseline(), {})
        audit_trace(row)
        audit_recovery(row)
        rows.append(row)
        assert row["calls"][0]["returned_tools"] == ["read_file"] * 4 and "call_0" not in str(row)
        assert row["calls"][0]["streamed"] is streamed
    before, after = rows
    assert before["failure_kind"] == ("tool_format" if streamed else "tool_scope")
    assert before["calls"][0]["request_sha256"] == after["calls"][0]["request_sha256"]
    assert len(before["calls"]) == 1 and after["calls"][1]["batch_hint"]
    assert after["outcome"] == "no_patch" and len(after["trace"][0]["ops"]) == 3
    stats = summary(rows, "peak", "recovery")["all"]
    assert stats["before"]["early_stops"] == stats["after"]["narrowed"] == 1
    assert stats["after"]["early_stops"] == stats["before"]["narrowed"] == 0
    after["calls"][1]["batch_hint"] = False
    with pytest.raises(ValueError, match="batch hint"):
        audit_recovery(after)


def test_out_of_scope_or_sensitive_tail_cannot_be_hidden_by_truncation(tmp_path):
    project = EditProject(
        modules(tmp_path / "sample"), "sample", KEY, selected=[f"module{i}.py" for i in range(3)]
    )
    for tail in [call(3, "read_file", file="module3.py"), call(KEY, "read_file", file="module0.py")]:
        batch = reads(3) + [tail]
        model = DeepSeekModel(KEY, httpx.MockTransport(lambda _, b=batch: sse(b)), project=project)
        with pytest.raises(TaskFailure):
            model.query([])
        assert not project.seen and not project.originals


@pytest.mark.parametrize("arg", [{"edit_recovery": False}, {"agent_type": "BeforeRecovery"}])
def test_policy_comparison_is_not_selectable_over_http(client, arg):
    data = request_data(intent="edit", allow_project=True, **arg)
    data["workspace_id"] = client.app.state.store.register(modules(client.test_root)).id
    assert client.post("/api/runs", json=data).status_code == 422
    assert not client.app.state.store.active()


def test_legacy_and_recovered_runs_warn_and_pause_on_the_same_duplicate_rounds(tmp_path):
    rows = []
    for arm in ("before", "after"):
        queue = [response([call(i, "search_code", query=CASES[0].legacy)]) for i in range(4)] + [response()]
        meter = PairedMeter(
            "peak", Decimal(1), send=lambda _, q=queue: q.pop(0), experiment="recovery-stress"
        )
        row = trial(tmp_path / arm, CASES[0], "runbook", arm, meter, KEY, baseline(), {})
        audit_trace(row)
        audit_recovery(row)
        assert [t["notice"] for t in row["trace"]] == [None, "warning", "pause", "pause", None]
        assert [c["guidance"] for c in row["calls"]] == [False, False, True, True, True]
        assert row["calls"][-1]["budget_hint"] is (arm == "after")
        rows.append(row)
    assert [c["request_sha256"] for c in rows[0]["calls"][:4]] == [
        c["request_sha256"] for c in rows[1]["calls"][:4]
    ]


def test_recovery_report_and_paired_table_match_observed_outcomes():
    data = json.loads(RECOVERY.read_text(encoding="utf8"))
    result = audit(data, baseline())
    assert result["pairs"] == 20 and result["tasks"] == 40
    assert paired_table(data) in RECOVERY.with_suffix(".md").read_text(encoding="utf8")
    result = matched_outcomes(data["rows"])
    assert result["paired"] == dict(both=6, gained=10, lost=1, neither=3)
    assert result["both_oversized"] == dict(pairs=9, submitted_after=8, verified_after=7)
    for arm in ("before", "after"):
        stats = data["summary"]["all"][arm]
        rows = [r for r in data["rows"] if r["arm"] == arm]
        assert stats["calls"] == sum(len(r["calls"]) for r in rows)
        assert stats["early_stops"] + stats["stopped_at_limit"] == sum(
            r["outcome"] == "task_failed" for r in rows
        )
        assert stats["narrowed"] == sum(c["batch_hint"] for r in rows for c in r["calls"])
        assert stats["verified"] == sum(r["verified"] for r in rows)


def test_both_recovery_reports_use_original_tickets_and_count_failures():
    main, stress = (json.loads(p.read_text(encoding="utf8")) for p in (RECOVERY, RECOVERY_STRESS))
    controls = baseline()
    totals = compare_recovery(main, stress, controls)
    assert paired_table(stress) in RECOVERY.with_suffix(".md").read_text(encoding="utf8")
    for report, previous in ((main, CURRENT), (stress, STRESS)):
        old = json.loads(previous.read_text(encoding="utf8"))
        originals = {(r["id"], r["scenario"]): r["calls"][0]["request_sha256"] for r in old["rows"]}
        for r in report["rows"]:
            assert originals[r["id"], r["scenario"]] == r["calls"][0]["request_sha256"]
    assert totals["paired"] == dict(both=11, gained=12, lost=2, neither=5)
    assert totals["calls"] == 334 and totals["cost_cny"] == "0.62553744"
    assert totals["unique_patches"] == 33
    for arm, expected in (("before", (13, 12, 153, "0.24684348")), ("after", (23, 0, 181, "0.37869396"))):
        stats = totals["groups"][arm]
        assert (stats["verified"], stats["early_stops"], stats["calls"], stats["cost_cny"]) == expected
        assert stats["stopped_at_limit"] == 2 and stats["cost_cny"] == stats["peak_cny"]
        assert stats["verified"] + stats["outcomes"]["tests_failed"] == stats["multifile"]
    with pytest.raises(ValueError, match="Wrong recovery cohort"):
        compare_recovery(main, main, controls)


@pytest.mark.parametrize("arm", ["before", "after"])
def test_last_minute_read_is_charged_but_never_executed_or_retried(tmp_path, arm):
    case = CASES[0]
    requests = []
    reads = [
        *[[call(i, "search_code", query=case.legacy)] for i in range(4)],
        [call(4, "list_files")],
        [call(5, "read_file", file=next(iter(case.files)))],
        [call(6, "read_file", file=PUBLIC)],
        [call(7, "read_file", file="compat/bridge.py")],
    ]

    def send(req):
        requests.append(json.loads(req.content))
        return sse(reads.pop(0))

    meter = PairedMeter("peak", Decimal(1), send=send, experiment="recovery-stress")
    row = trial(tmp_path, case, "runbook", arm, meter, KEY, baseline(), {})
    audit_trace(row)
    audit_recovery(row)
    assert len(requests) == LIMIT and not reads
    assert [tool["function"]["name"] for tool in requests[-1]["tools"]] == ["propose_patch"]
    assert row["failure_kind"] == "tool_scope" and not row["trace"][-1]["ops"]
    stats = summary([row], "peak", "recovery-stress")["all"][arm]
    assert stats["early_stops"] == 0 and stats["stopped_at_limit"] == 1
    assert stats["budget_hints"] == (3 if arm == "after" else 0)
    assert stats["cost_cny"] == f"{LIMIT * Decimal('0.00016240'):.8f}"


@pytest.mark.parametrize("tamper", ["read_count", "truncated", "notified", "budget", "scope", "old"])
def test_recovery_audit_rejects_misleading_tool_counts_or_policy_claims(tamper):
    data = json.loads(RECOVERY.read_text(encoding="utf8"))
    row, i = next((r, i) for r in data["rows"] for i, t in enumerate(r["trace"]) if t["narrowed"])
    call = row["calls"][i]
    if tamper == "read_count":
        call["returned_tools"].pop()
    elif tamper == "truncated":
        row["trace"][i]["narrowed"] = False
    elif tamper == "notified":
        row["calls"][i + 1]["batch_hint"] = False
    elif tamper == "budget":
        row["calls"][0]["budget_hint"] = True
    elif tamper == "scope":
        call["returned_tools"][-1] = "propose_patch"
    else:
        row["arm"] = "before"
    with pytest.raises(ValueError):
        audit_recovery(row)

"""No network or generated candidate execution. Actual Docker replay is an explicit benchmark command."""

import ast
import json
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from bench import live_multifile
from bench.audit_multifile import CURRENT, STRESS, audit, audit_trace, paired_table
from bench.check_multifile import BASELINE, validate
from bench.deepseek_usage import Meter, money
from bench.export_multifile import export
from bench.live_multifile import STRESS_SHA256, PairedMeter, trial
from bench.multifile_cases import CASES, HIDDEN, PUBLIC
from bench.multifile_metrics import (
    ARMS,
    SCENARIOS,
    canonical,
    prompt,
    prompt_digest,
    schedule,
    shadow,
    summary,
    verified,
)
from codepilot import verification
from test_live_repairs import response
from test_provider import call


def baseline():
    return validate(json.loads(BASELINE.read_text(encoding="utf8")))


def test_multifile_fixture_boundaries_and_schedule():
    controls = baseline()
    plan = list(schedule())
    assert len(plan) == 40
    assert Counter((s, a) for _, s, a in plan[::2]) == {(s, a): 5 for s in SCENARIOS for a in ARMS}
    assert Counter(s for _, s, _ in plan[::4]) == dict(regular=5, repeat=5)
    assert len({(case.id, s, a) for case, s, a in plan}) == 40
    for case in CASES:
        assert case.id in controls["cases"]
        assert case.prompt("repeat").startswith(case.prompt("regular"))
        full, partial, user = case.tree("reference"), case.tree("partial"), case.tree()
        assert HIDDEN not in user and len(case.public) == 3 and len(case.hidden) == 5
        assert sum(full[f] != user[f] for f in user) == 2
        assert sum(partial[f] != user[f] for f in user) == 1
        assert full[PUBLIC] == partial[PUBLIC] == user[PUBLIC]
        for tree in (user, full, partial):
            for raw in tree.values():
                assert case.legacy.encode() not in raw
                ast.parse(raw)
        ast.parse(case.tree(include_hidden=True)[HIDDEN])


@pytest.mark.parametrize("arm", ARMS)
def test_matched_task_records_and_blind_holdouts(tmp_path, monkeypatch, arm):
    case = CASES[0]
    controls = baseline()
    original = case.tree()
    reference = case.tree("reference")
    edits = [
        dict(
            file=f,
            operation="replace",
            old_text=original[f].decode().strip(),
            new_text=reference[f].decode().strip(),
        )
        for f in case.files
        if reference[f] != original[f]
    ]
    requests = []

    def send(request):
        assert not (tmp_path / "repair" / HIDDEN).exists()
        body = json.loads(request.content)
        assert body["temperature"] == 0 and body["thinking"] == {"type": "disabled"}
        assert HIDDEN not in str(body) and "test_combined" not in str(body)
        assert "100000000000000005" not in str(body)
        requests.append(body)
        n = len(requests)
        if n <= 3:
            return response([call(n, "search_code", query=case.legacy, mode="exact")])
        if n == 4:
            return response(
                [call(4, "read_file", file="charges.py"), call(5, "read_file", file="rebates.py")]
            )
        return response([call(6, "propose_patch", summary="修复", changes=edits)])

    def suite(cli, image, folder, data, tests, secrets):
        assert sorted(tests) == sorted([PUBLIC, HIDDEN])
        assert data == case.tree("reference" if folder.name == "after" else "original", include_hidden=True)
        return {
            (path, "Checks.test_" + label): "pass"
            if folder.name == "after" or label in {"exact", "zero"}
            else "fail"
            for path, cases in ((PUBLIC, case.public), (HIDDEN, case.hidden))
            for label, _, _ in cases
        }

    monkeypatch.setattr(verification, "docker_cli", lambda _: (["docker"], controls["image"]))
    monkeypatch.setattr(verification, "run_suite", suite)
    meter = PairedMeter("peak", Decimal(1), send=send)
    candidates = {}
    row = trial(tmp_path, case, "repeat", arm, meter, "fixture-credential-only", controls, candidates)
    audit_trace(row)
    assert row["outcome"] == "verified" and len(row["changed"]) == 2
    assert row["patch_sha256"] == canonical(candidates[row["patch_sha256"]])
    assert len(requests) == len(row["calls"]) == 5
    assert all(value not in str(row) for value in ("fixture-credential-only", str(tmp_path), case.legacy))
    expected = [None, "warning", "pause", "recovered", None]
    assert list(shadow(row["trace"])) == expected
    assert [s["notice"] for s in row["trace"]] == (expected if arm == "on" else [None] * 5)
    assert [c["guidance"] for c in row["calls"]] == [False, False, arm == "on", arm == "on", False]
    assert row["trace"][2]["choice"] == ("continue" if arm == "on" else None)
    stats = summary([row], "peak")["repeat"][arm]
    assert stats["cost_cny"] == money(meter.spent) == stats["per_verified_cny"]
    assert stats["legacy_rounds"] == 3 and stats["repeated_rounds"] == 2
    assert stats["repeated_tasks"] == stats["verified"] == 1
    for field, value in (("frozen_changes", 1), ("regressions", 1), ("fixed", 1), ("image", "different")):
        assert not verified(
            {**row["verification"], field: value}, controls["cases"][case.id]["original"], controls["image"]
        )


def test_multifile_no_patch_charged_and_limits(tmp_path):
    meter = PairedMeter("peak", Decimal(1), send=lambda _: response())
    assert meter.max_requests == 320 and Meter("peak", Decimal(1)).max_requests == 90
    with pytest.raises(ValueError):
        Meter("peak", Decimal(1), max_requests=321)
    row = trial(tmp_path, CASES[0], "regular", "off", meter, "fixture-credential-only", baseline(), {})
    assert row["outcome"] == "no_patch" and not row["verified"]
    stats = summary([row], "peak")["all"]["off"]
    assert stats["calls"] == stats["tasks"] == 1 and stats["per_verified_cny"] is None
    assert stats["cost_cny"] == money(meter.spent) and stats["uncached_cny"] == "0.00028000"


def test_balance_sampling_stores_only_deltas_and_stops(monkeypatch):
    def sample(_):
        entry = next(values)
        if isinstance(entry, Exception):
            raise entry
        return Decimal(entry)

    values = iter([httpx.ReadTimeout("offline"), "26.98", "26.92"])
    delays = []
    saves = []
    report = {"cost_cny": "0.083"}
    monkeypatch.setattr(live_multifile, "balance", sample)
    monkeypatch.setattr(live_multifile, "time", SimpleNamespace(monotonic=lambda: 0, sleep=delays.append))
    live_multifile.settle("fake-key", Decimal(27), report, lambda: saves.append(True))
    assert [x["delta_cny"] for x in report["balance_samples"]] == ["0.02", "0.08"]
    assert delays == [2, 60, 180] and len(saves) == 2
    assert "fake-key" not in str(report) and all(
        set(x) == {"at", "delta_cny"} for x in report["balance_samples"]
    )


def test_real_run_refuses_existing_path_before_accessing_balance(tmp_path, monkeypatch):
    path = tmp_path / "results.json"
    path.write_text("previous results", encoding="utf8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock-key")
    monkeypatch.setattr(live_multifile, "balance", lambda key: pytest.fail("Network request"))
    with pytest.raises(ValueError, match="new output"):
        live_multifile.run(path, "peak", Decimal(1))
    assert path.read_text(encoding="utf8") == "previous results"


def test_invalid_holdout_baseline_is_rejected():
    controls = baseline()
    controls["cases"]["invoice"]["partial"].update(failed=0, passed=8, acceptance_passed=5)
    with pytest.raises(ValueError, match="partial patch"):
        validate(controls)


def test_separate_stress_schedule_and_frozen_prompt():
    assert prompt_digest("stress") == STRESS_SHA256
    assert PairedMeter("peak", Decimal(1), experiment="stress").max_requests == 160
    plan = list(schedule("stress"))
    assert len(plan) == 20 and Counter(a for _, _, a in plan[::2]) == {"on": 5, "off": 5}
    for case, scenario, _ in plan:
        assert scenario == "runbook"
        text = prompt(case, scenario)
        assert text.startswith(case.prompt("regular")) and case.legacy in text
        assert "纠偏" not in text and "提醒" not in text and HIDDEN not in text


def test_workbench_examples_are_blind_and_never_overwrite(tmp_path):
    dest = tmp_path / "samples"
    export(dest)
    with pytest.raises(FileExistsError):
        export(dest)
    tickets = (dest / "README.md").read_text(encoding="utf8")
    for case in CASES:
        project = dest / "projects" / case.id
        assert {
            p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()
        } == case.tree()
        assert (dest / "holdouts" / case.id / HIDDEN).read_bytes() == case.tree(include_hidden=True)[HIDDEN]
        assert prompt(case, "runbook") in tickets


def test_shadow_ignores_batch_duplicates_and_observes_new_information():
    def step(*ids):
        return {"ops": [{"id": n, "outcome": "data" if n else "changed"} for n in ids]}

    steps = [step(1, 1, 2), step(1, 3), step(3), step(), step(3), step(0), step(3)]
    assert list(shadow(steps)) == [None, None, "warning", None, "pause", "recovered", None]


def test_out_of_scope_patch_is_not_a_success(tmp_path):
    def send(request):
        edit = dict(file="new.py", operation="add", new_text="def f(): return 42\n")
        return response([call(1, "propose_patch", summary="新增", changes=[edit])])

    meter = PairedMeter("peak", Decimal(1), send=send)
    artifacts = {}
    row = trial(tmp_path, CASES[0], "regular", "on", meter, "fixture-credential-only", baseline(), artifacts)
    assert row["submitted"] and not row["verified"] and row["outcome"] == "scope_violation"
    assert not artifacts and not (tmp_path / "repair" / "new.py").exists()
    assert summary([row], "peak")["regular"]["on"]["cost_cny"] == money(meter.spent)


def test_invalid_batch_logged_without_raw_arguments(tmp_path):
    invalid = [call(i, "read_file", file="private-mock-text.py") for i in range(4)]
    meter = PairedMeter("peak", Decimal(1), send=lambda _: response(invalid))
    row = trial(tmp_path, CASES[0], "regular", "off", meter, "fixture-credential-only", baseline(), {})
    assert row["outcome"] == "task_failed" and row["failure_kind"] == "tool_scope"
    assert "private-mock-text" not in str(row) and len(row["calls"]) == 1
    audit_trace(row)


def test_streamed_invalid_batch_is_charged_before_parse(tmp_path):
    def send(_):
        frame = response().json()
        frame["choices"] = [{"delta": {"tool_calls": [{"index": 3, "id": "mock-private-call"}]}}]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="data: " + json.dumps(frame) + "\n\ndata: [DONE]\n\n",
        )

    meter = PairedMeter("peak", Decimal(1), send=send)
    row = trial(tmp_path, CASES[0], "regular", "on", meter, "fixture-credential-only", baseline(), {})
    assert row["outcome"] == "task_failed" and row["failure_kind"] == "tool_format"
    assert "mock-private-call" not in str(row) and len(row["calls"]) == 1
    assert row["calls"][0]["cost_cny"] == money(meter.spent)
    audit_trace(row)


@pytest.mark.parametrize(("path", "pairs"), [(CURRENT, 20), (STRESS, 10)])
def test_real_pair_inventory_pricing_and_markdown(path, pairs):
    data = json.loads(path.read_text(encoding="utf8"))
    results = audit(data, baseline())
    assert results["pairs"] == pairs and results["tasks"] == 2 * pairs
    assert results["requests"] == sum(len(item["calls"]) for item in data["rows"])
    assert paired_table(data) in CURRENT.with_suffix(".md").read_text(encoding="utf8")
    assert all(name not in str(data) for name in ("DEEPSEEK_API_KEY", "Authorization", "total_balance"))


@pytest.mark.parametrize(
    "fault", ["duplicate", "prompt", "hint", "charge", "cache", "score", "candidate", "frozen"]
)
def test_audit_rejects_corrupted_measurement(fault):
    data = json.loads(CURRENT.read_text(encoding="utf8"))
    first = data["rows"][0]
    if fault == "duplicate":
        data["rows"][1] = first
    elif fault == "prompt":
        first["calls"][0]["request_sha256"] = "0" * 64
    elif fault == "hint":
        next(c for r in data["rows"] for c in r["calls"] if c["guidance"])["guidance"] = False
    elif fault == "charge":
        first["calls"][0]["cost_cny"] = "0"
    elif fault == "cache":
        first["calls"][0]["hit"] += 1
    elif fault == "score":
        next(r for r in data["rows"] if r["outcome"] == "tests_failed")["verified"] = True
    elif fault == "candidate":
        data["candidates"][first["patch_sha256"]]["../test_service.py"] = "pass"
    else:
        first["verification"]["frozen_changes"] = 1
    with pytest.raises(ValueError):
        audit(data, baseline())

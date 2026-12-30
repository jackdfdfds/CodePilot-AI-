"""Recompute the 30 auto-entry pairs, without making a model request."""

import os
from collections import Counter
from decimal import Decimal

import pytest
from bench import audit_unified as study
from bench.check_interfaces import GUARDS, check_project
from bench.check_multifile import BASELINE
from bench.multifile_cases import CASES
from bench.multifile_metrics import LIMIT, RECOVERY_ARMS, canonical

DOCS = BASELINE.parent


def archives():
    return [study.read(study.MAIN), study.read(study.STRESS)], study.read(BASELINE), study.read(study.CHECKS)


def test_all_unified_pairs_and_charges_match_the_report():
    reports, controls, results = archives()
    totals = study.compare(reports, controls, results)
    assert study.table(totals) in (DOCS / "v5-unified.md").read_text(encoding="utf8")
    assert [u["pairs"] for u in totals["usage"]] == [20, 10]
    assert len(totals["tickets"]) == sum(totals["all"]["paired"].values()) == 30
    for arm in RECOVERY_ARMS:
        rows = [r for data in reports for r in data["rows"] if r["arm"] == arm]
        stopped = [s for data in reports for s in data.get("network_stops", []) if s["arm"] == arm]
        calls = [c for row in [*rows, *stopped] for c in row["calls"]]
        assert all(r["intent"] == "auto" and 0 < len(r["calls"]) <= LIMIT for r in rows)
        assert Counter(r["id"] for r in rows) == {case.id: 3 for case in CASES}
        stats = totals["all"][arm]
        assert stats["tasks"] == 30 and stats["calls"] == len(calls)
        assert Decimal(stats["cost_cny"]) == sum(Decimal(c["cost_cny"]) for c in calls)
        _, cold, output = map(Decimal, reports[0]["cny_per_million"])
        assert Decimal(stats["uncached_cny"]) * 1_000_000 == sum(
            c["prompt"] * cold + c["completion"] * output for c in calls
        )
        assert stats["passed_8"] == sum(r["verified"] for r in rows)
        assert stats["early_no_patch"] + stats["exhausted"] + stats["submitted"] == 30
        assert stats["failed_submissions"] + stats["passed_strict"] == stats["submitted"]
        assert stats["passed_strict"] + stats["failed_extra"] == stats["passed_8"]
        assert stats["passed_strict"] == sum(
            r["verified"] and (r["id"] not in GUARDS or not results["cases"][r["id"]][r["patch_sha256"]])
            for r in rows
        )
        assert totals["extended"][arm]["tasks"] == 9 and totals["orders"][arm]["tasks"] == 3
        for key in ("tasks", "passed_8", "passed_strict", "calls", "state_guided"):
            assert stats[key] == totals["other"][arm][key] + totals["orders"][arm][key]
            assert stats[key] == sum(v[arm][key] for v in totals["scenarios"].values())
        assert totals["other"][arm]["state_guided"] == 0
    assert totals["orders"]["before"]["state_guided"] == 0
    assert totals["orders"]["after"]["state_guided"] == 3


def test_orders_all_three_auto_repairs_keep_the_original_state_transitions():
    reports, _, results = archives()
    tickets = {
        (row["scenario"], row["arm"]): row
        for data in reports
        for row in data["rows"]
        if row["id"] == "orders"
    }
    for scenario in ("regular", "repeat", "runbook"):
        before, after = [tickets[scenario, arm] for arm in RECOVERY_ARMS]
        assert len(before["calls"]) == len(after["calls"])
        assert after["changed"] == ["ledger.py", "stock.py"]
        assert study.score(after, results) == []
        assert study.stringent(after, results)
        assert study.stringent(before, results) == (scenario != "regular")


def test_orders_regular_preserves_caller_and_same_business_edits():
    reports, _, results = archives()
    data = reports[0]
    rows = {r["arm"]: r for r in data["rows"] if r["id"] == "orders" and r["scenario"] == "regular"}
    before, after = [data["candidates"][rows[arm]["patch_sha256"]] for arm in RECOVERY_ARMS]
    assert set(after) == {"stock.py", "ledger.py"}
    assert {path: value for path, value in before.items() if path != "orders.py"} == after
    failures = study.score(rows["before"], results)
    assert {name.split(".")[-1] for name in failures} == {"test_lifecycle", "test_replay"}
    assert not study.stringent(rows["before"], results)
    assert study.stringent(rows["after"], results)


@pytest.mark.parametrize(
    "issue,match",
    [
        ("intent", "intent"),
        ("entrypoint", "protocol"),
        ("old_system", "system"),
        ("same_forged_first", "Changed unified input"),
        ("missing", "Missing trial"),
        ("treatment", "State hint"),
        ("missing_hint", "State hint"),
        ("price", "Incorrect price"),
        ("replay", "Missing candidate"),
        ("old_run", "both unified"),
    ],
)
def test_reject_incompatible_or_incomplete_comparisons(issue, match):
    reports, controls, results = archives()
    data = reports[0]
    row = data["rows"][0]
    if issue == "intent":
        row["intent"] = "edit"
    elif issue == "entrypoint":
        data["parameters"]["entrypoint"] = "direct"
    elif issue == "old_system":
        row["calls"][0]["auto_system"] = False
    elif issue == "same_forged_first":
        for member in data["rows"][:2]:
            member["calls"][0]["request_sha256"] = "e" * 64
    elif issue == "missing":
        data["rows"].pop()
    elif issue == "treatment":
        row["calls"][0]["state_hint"] = True
    elif issue == "missing_hint":
        item = next(c for r in data["rows"] for c in r["calls"] if c["state_hint"])
        item["state_hint"] = False
    elif issue == "price":
        row["calls"][0]["cost_cny"] = "0"
    elif issue == "replay":
        results["cases"]["orders"].pop("original")
    else:
        reports[1] = study.read(DOCS / "v5-completion-stress.json")
    with pytest.raises(ValueError, match=match):
        study.compare(reports, controls, results)


def test_non_submission_and_interrupted_calls_cannot_disappear():
    reports, _, checks = archives()
    call = reports[0]["rows"][0]["calls"][0]
    failed = dict(id="orders", submitted=False, verified=False, calls=[call] * LIMIT)
    metrics = study.metrics([failed], [dict(calls=[call])], checks, reports[0]["tariff"])
    assert metrics["tasks"] == metrics["exhausted"] == metrics["interrupted_calls"] == 1
    assert metrics["calls"] == LIMIT + 1 and metrics["passed_strict"] == 0
    assert Decimal(metrics["cost_cny"]) == Decimal(call["cost_cny"]) * (LIMIT + 1)
    assert metrics["per_fixed_cny"] is None
    stopped = dict(failed, calls=[call, call])
    metrics = study.metrics([stopped, failed], [], checks, reports[0]["tariff"])
    assert metrics["early_no_patch"] == metrics["exhausted"] == 1
    assert metrics["submitted"] == metrics["failed_submissions"] == 0
    assert metrics["calls"] == LIMIT + 2


@pytest.mark.skipif(os.getenv("CODEPILOT_VERIFY_DOCKER") != "1", reason="opt in to local Docker integration")
def test_replay_archived_order_regression_and_restore_only_the_caller(tmp_path):
    archive = study.read(DOCS / "v5-preserve-scope.json")
    controls = study.read(BASELINE)
    case = next(c for c in CASES if c.id == "orders")
    key = "1a14522ce01548e0137e8754891a72b8378db933643be8cf06a17a9529730940"
    candidate = archive["candidates"][key]
    assert canonical(candidate) == key
    project = tmp_path / "repair"
    original = case.tree()
    for name, content in original.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(candidate[name].encode() if name in candidate else content)
    passed, message = check_project(project, controls, preserve=True)
    assert not passed and "13/14" in message and "test_unknown_cancel_does_not_block_booking" in message
    (project / "orders.py").write_bytes(original["orders.py"])
    passed, message = check_project(project, controls, preserve=True)
    assert passed and "14/14" in message

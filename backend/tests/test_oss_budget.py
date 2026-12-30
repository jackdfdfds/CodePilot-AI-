"""Audits for the paired budget comparison. No paid calls or Docker required."""

import json
from copy import deepcopy
from decimal import Decimal

import pytest
from bench.oss_budget import (
    ARMS,
    CASES,
    CHANGES,
    CUE,
    TWELVE,
    breakdown,
    check_lock,
    comparison,
    digest,
    expected,
    original,
    read_run,
    totals,
    variants,
)

LOCK = "d5e4a5fea965054b798ca33ab58f5693b4e531d8049a7d79080e7ec1412f6984"


def test_protocol_changes_only_four_budget_settings():
    data = original()
    cfg = expected(data)
    assert digest(cfg) == LOCK
    assert cfg["max_calls"] == 12
    assert {k for k, v in cfg.items() if v != data["protocol"][k]} == {"task_sha256", "max_calls", "sources"}
    assert {k for k, v in cfg["sources"].items() if v != data["protocol"]["sources"][k]} == set(CHANGES)
    versions = variants()
    assert b"step_limit=12" in versions["oss_mini.py"]
    assert b"LIMIT = 12" in versions["oss_results.py"]
    assert b"max_requests=120" in versions["oss_live.py"]
    revised = json.loads(versions["oss_cases.json"])
    assert revised["cases"] == list(CASES.values())
    assert CUE.replace(" 8 ", " 12 ") in revised["template"]


def test_eight_call_ledger_counts_all_charged_attempts():
    old = original()
    a, b = [totals(breakdown(old, arm)) for arm in ARMS]
    assert (a["limit"], a["passing"], a["delivered"], a["calls"]) == (10, 3, 0, 80)
    assert (b["limit"], b["passing"], b["delivered"], b["calls"]) == (0, 8, 8, 61)
    assert a["cost"] + b["cost"] == Decimal("0.73657728")
    assert a["cost_per_delivered"] is None
    assert b["cost_per_passing"] == Decimal("0.03970181")
    assert not a["extra_cost"] and not b["extra_calls"]


def test_trial_transition_at_request_nine():
    old = original()
    row = deepcopy(next(r for r in old["rows"] if r["arm"] == "mini" and r["id"] == "M3"))
    row["calls"].append(dict(row["calls"][0], cost_cny="0.00012345"))
    new = totals(breakdown({"rows": [row], "controls": old["controls"]}, "mini"))
    assert new["extra_cost"] == Decimal("0.00012345")
    assert new["extra_calls"] == 1 and new["over_eight"] == ["M3"]
    assert new["passing"] == 1 and new["delivered"] == 0


def test_control_or_price_change_invalidates_comparison():
    old = original()
    data = dict(controls=deepcopy(old["controls"]), protocol=expected(old), protocol_sha256=LOCK)
    check_lock(data, old)
    data["controls"]["M3"]["fixed"]["total"] -= 1
    with pytest.raises(ValueError, match="snapshots"):
        check_lock(data, old)
    data["controls"] = old["controls"]
    data["protocol"]["rates"]["peak"][1] += 1
    with pytest.raises(ValueError, match="planned"):
        check_lock(data, old)


def test_changing_budget_does_not_reuse_old_attempts():
    baseline = original()
    run = read_run()
    report = comparison(baseline, run)
    assert run["protocol_sha256"] == LOCK
    assert run["controls"] == baseline["controls"]
    assert run["settlement"]["within_one_fen"]
    for arm in ARMS:
        before = breakdown(baseline, arm)
        after = breakdown(run, arm)
        result = report[arm]
        stats = result["twelve"]
        assert len(before) == len(after) == 10
        assert all(1 <= c["calls"] <= 12 for c in after.values())
        assert sum(max(0, c["calls"] - 8) for c in after.values()) == stats["extra_calls"]
        assert stats["extra_cost"] + result["change_first_eight_cost"] == result["change_cost"]
        assert sorted(result["delivery_gain_already_passed"] + result["delivery_gain_new_pass"]) == sorted(
            result["delivered"]["gained"]
        )
        for k in ("passing", "delivered"):
            assert stats[k] - result["eight"][k] == len(result[k]["gained"]) - len(result[k]["lost"])
    for old, new in zip(baseline["rows"], run["rows"], strict=True):
        assert (old["id"], old["arm"], old["snapshot"]) == (new["id"], new["arm"], new["snapshot"])
        assert old["calls"][0]["request_sha256"] != new["calls"][0]["request_sha256"]
        assert all(c["prompt"] > 100 and c["tariff"] == "peak" for c in new["calls"])


def test_published_budget_changes_and_cost_attribution():
    run = read_run()
    report = comparison(original(), run)
    mini, cp = report["mini"], report["codepilot"]
    assert mini["delivery_gain_already_passed"] == ["H2"]
    assert mini["passing"] == {"gained": [], "lost": ["M3"]}
    assert mini["delivered_after_eight"] == ["H2"]
    assert cp["delivered_after_eight"] == ["M1", "H3"]
    assert cp["passing"] == cp["delivered"] == {"gained": [], "lost": []}
    for arm, reference in [
        (mini, (1, 2, 9, 117, 37, "0.59647936", "0.16295056")),
        (cp, (8, 8, 0, 67, 5, "0.27321416", "0.03194664")),
    ]:
        stats = arm["twelve"]
        assert (
            tuple(stats[k] for k in ("delivered", "passing", "limit", "calls", "extra_calls"))
            == reference[:5]
        )
        assert stats["cost"] == Decimal(reference[5])
        assert stats["extra_cost"] == Decimal(reference[6])
        assert not arm["delivery_gain_new_pass"]
        for size in ["eight", "twelve"]:
            tokens = arm["tokens_" + size]
            assert sum(Decimal(x["cost_cny"]) for x in tokens.values()) == arm[size]["cost"]
    assert cp["tokens_twelve"]["miss"]["tokens"] - cp["tokens_eight"]["miss"]["tokens"] == -24396
    assert cp["change_cost"] == Decimal("-0.04440032")
    assert Decimal(run["settlement"]["balance_delta_cny"]) == Decimal("0.87")


@pytest.mark.parametrize(
    "bad", ["extra", "row", "price", "cache", "date", "source", "grade", "patch", "balance", "reused"]
)
def test_offline_comparison_rejects_inconsistent_evidence(bad):
    data = json.loads(TWELVE.read_text("utf8"))
    row = next(r for r in data["rows"] if r["outcome"] == "verified")
    if bad == "extra":
        row["calls"] = [row["calls"][0]] * 13
    elif bad == "row":
        data["rows"][0], data["rows"][1] = data["rows"][1], data["rows"][0]
    elif bad == "price":
        row["calls"][-1]["cost_cny"] = "0.00000000"
    elif bad == "cache":
        row["calls"][-1]["miss"] += 1
    elif bad == "date":
        row["calls"][0]["at"] = original()["rows"][0]["calls"][0]["at"]
    elif bad == "source":
        row["snapshot"] = "0" * 64
    elif bad == "grade":
        row["score"]["total"] -= 1
    elif bad == "patch":
        row["patch"] = {}
    elif bad == "reused":
        data["rows"][0]["calls"][0]["request_sha256"] = original()["rows"][0]["calls"][0]["request_sha256"]
    else:
        data["settlement"]["usage_cny"] = "0"
    with pytest.raises(ValueError):
        comparison(original(), data)

"""Meter and benchmark regressions. Tests never contact a real model."""

import json
from decimal import Decimal

import httpx
import pytest
from bench import live_repairs
from bench.audit_repairs import CURRENT, REFERENCE, audit
from bench.deepseek_usage import MODEL, Meter, MeterError, money, read_usage
from bench.live_repairs import ARMS, CASES, HOLDOUT, MODULE, PUBLIC, order, summary, trial
from codepilot import verification
from codepilot.catalog import DEEPSEEK
from test_provider import call

USAGE = dict(prompt_tokens=100, completion_tokens=10, prompt_cache_hit_tokens=60, prompt_cache_miss_tokens=40)


def response(calls=None):
    return httpx.Response(
        200,
        json={
            "model": MODEL,
            "usage": USAGE,
            "choices": [{"message": {"tool_calls": calls, "content": "no-patch" if not calls else ""}}],
        },
    )


def test_meter_counts_both_cache_rates_and_sse_trailer():
    body = dict(model=MODEL, usage=USAGE, choices=[])
    event = httpx.Response(
        200,
        headers={"content-type": "text/event-stream; charset=utf-8"},
        content="data: " + json.dumps(body) + "\n\ndata: [DONE]\n\n",
    )
    assert read_usage(event, "peak")["cost_cny"] == "0.00016240"
    assert read_usage(response(), "offpeak")["cost_cny"] == "0.00008120"
    body["usage"] = dict(USAGE, prompt_tokens=99)
    with pytest.raises(MeterError):
        read_usage(httpx.Response(200, json=body), "peak")
    body["usage"] = {"prompt_tokens": 10, "completion_tokens": 0}
    with pytest.raises(MeterError):
        read_usage(httpx.Response(200, json=body), "peak")


def test_no_send_if_over_budget_or_wrong_endpoint():
    with pytest.raises(ValueError):
        Meter("peak", Decimal("1.01"))
    for url, limit in [(DEEPSEEK.url, "0.001"), ("https://invalid.example/", "1")]:
        meter = Meter("peak", Decimal(limit), send=lambda _: pytest.fail("unexpected outbound call"))
        request = httpx.Request(
            "POST", url, json=dict(model=MODEL, thinking={"type": "disabled"}, max_tokens=3072)
        )
        with pytest.raises(httpx.TransportError):
            meter.handle_request(request)
        assert not meter.records and meter.failure


@pytest.mark.parametrize("arm", ARMS)
def test_holdout_never_leaks_and_verify_is_separate(tmp_path, monkeypatch, arm):
    case = json.loads(CASES.read_bytes())[0]
    requests = []

    def send(request):
        data = json.loads(request.content)
        requests.append(data)
        if arm != "direct" and len(requests) == 1:
            return response([call(1, "read_file", file=MODULE), call(2, "read_file", file=PUBLIC)])
        edit = dict(file=MODULE, operation="replace", old_text=case["original"], new_text=case["correct"])
        return response([call(3, "propose_patch", summary="修复", changes=[edit])])

    def suite(cli, image, folder, data, tests, secrets):
        assert sorted(tests) == sorted([PUBLIC, HOLDOUT])
        value = "pass" if folder.name == "after" else "fail"
        return {
            (PUBLIC, "T.test_failure"): value,
            (PUBLIC, "T.test_guard"): "pass",
            (HOLDOUT, "T.test_edge"): value,
        }

    monkeypatch.setattr(verification, "docker_cli", lambda _: (["docker"], "test-image"))
    monkeypatch.setattr(verification, "run_suite", suite)
    meter = Meter("peak", Decimal("1"), send=send)
    row = trial(tmp_path, case, arm, meter, "mock-credential")
    assert row["verified"] and row["matches_reference"]
    assert len(requests) == len(row["calls"]) == (1 if arm == "direct" else 2)
    assert all("test_acceptance" not in str(v) and HOLDOUT not in str(v) for v in requests)
    assert "test_guard" in str(requests[-1])
    assert case["correct"] not in str(requests)
    assert not any(value in str(row) for value in ["mock-credential", str(tmp_path), case["correct"]])
    assert summary([row])[arm]["cost_cny"] == money(meter.spent)


def test_no_patch_still_costs_money_and_is_counted(tmp_path):
    meter = Meter("peak", Decimal(1), send=lambda _: response())
    row = trial(tmp_path, json.loads(CASES.read_bytes())[0], "v5", meter, "mock-credential")
    item = summary([row])["v5"]
    assert not row["verified"] and item["tasks"] == item["calls"] == 1
    assert item["cost_cny"] == "0.00016240" and item["per_verified_cny"] is None
    assert sum(order(i).index("v5") < order(i).index("no_correction") for i in range(10)) == 5


def test_invalid_last_turn_is_charged_even_without_saved_usage(tmp_path):
    meter = Meter("peak", Decimal(1), send=lambda _: response([call(1, "read_file", file=MODULE)]))
    row = trial(tmp_path, json.loads(CASES.read_bytes())[0], "direct", meter, "mock-credential")
    assert row["outcome"] == "task_failed" and not row["submitted"]
    assert len(row["calls"]) == 1 and row["calls"][0]["cost_cny"] == money(meter.spent)


def test_usage_and_verdict_audit_offline():
    data = json.loads(CURRENT.read_text(encoding="utf-8"))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    result = audit(data, reference)
    assert all(
        x["tasks"] == 10 and Decimal(x["zero_cache_cny"]) >= Decimal(x["cost_cny"])
        for x in result["arms"].values()
    )
    passed = next(r for r in data["rows"] if r["verified"])
    passed["verification"]["after"]["acceptance_passed"] = 0
    with pytest.raises(ValueError, match="verdict"):
        audit(data, reference)
    passed["verification"]["after"]["acceptance_passed"] = 1
    passed["calls"][0]["hit"] += 1
    with pytest.raises(ValueError, match="cache"):
        audit(data, reference)
    data["rows"].pop()
    with pytest.raises(ValueError, match="trial"):
        audit(data, reference)


def test_balance_recheck_preserves_early_delta_without_account_values(monkeypatch):
    amounts = iter([Decimal("12.32"), Decimal("12.28"), Decimal("12.26")])
    delays = []
    monkeypatch.setattr(live_repairs.time, "sleep", delays.append)
    monkeypatch.setattr(live_repairs, "balance", lambda _: next(amounts))
    recorded = list(live_repairs.balance_samples(Decimal("12.34"), "fixture-only", True))
    assert delays == [2, 58, 120]
    assert [r["delta_cny"] for r in recorded] == ["0.02", "0.06", "0.08"]
    assert all(set(r) == {"at", "delta_cny"} for r in recorded)

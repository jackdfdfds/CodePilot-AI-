"""Offline consistency check of V5 live measurements. No credentials or external dependencies."""

import argparse
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "docs" / "v5-repairs.json"
CURRENT = ROOT / "docs" / "v5-live-repairs.json"
LIMITS = {"direct": 1, "no_correction": 4, "v5": 4}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def count(value):
    return type(value) is int and value >= 0


def audit(data, reference):
    require(data.get("complete") and data["mode"] == "live", "Incomplete experiment")
    require(
        data["model"] == "deepseek-flash" and data["parameters"]["call_limits"] == LIMITS, "Protocol changed"
    )
    require(data["image"] == reference["image"], "Unexpected image")
    require(data["fixture_sha256"] == reference["fixture_sha256"], "Unexpected fixture set")
    rate = [Decimal(x) for x in data["cny_per_million"]]
    require(
        rate == [Decimal("0.02"), Decimal(1), Decimal(4)]
        if data["tariff"] == "offpeak"
        else data["tariff"] == "peak" and rate == [Decimal("0.04"), Decimal(2), Decimal(8)],
        "Unexpected prices",
    )
    before = {r["id"]: r["correct"]["before"] for r in reference["results"]}
    rows = data["rows"]
    keys = {(r["id"], r["arm"]) for r in rows}
    require(
        len(before) == 10
        and len(keys) == len(rows) == 30
        and keys == {(case, arm) for arm in LIMITS for case in before},
        "Missing or repeated trial",
    )
    started = datetime.fromisoformat(data["started_at"])
    finished = datetime.fromisoformat(data["finished_at"])
    paid = Decimal(0)
    result = {}
    for arm, limit in LIMITS.items():
        group = [r for r in rows if r["arm"] == arm]
        for r in group:
            require(0 < len(r["calls"]) <= limit, "Unexpected number of requests")
            v = r.get("verification")
            require(type(r["submitted"]) is bool and type(r["verified"]) is bool, "Missing verdict")
            if not v:
                require(
                    not r["verified"]
                    and r["outcome"]
                    in ({"scope_violation"} if r["submitted"] else {"no_patch", "task_failed"}),
                    "Missing tests",
                )
                continue
            require(r["submitted"] and v["image"] == data["image"], "Missing submission or image mismatch")
            require(re.fullmatch("[0-9a-f]{64}", r["patch_sha256"]), "Missing candidate digest")
            base = before[r["id"]]
            require(v["before"] == base, "Baseline differs from offline controls")
            after = v["after"]
            require(
                after
                and after["total"] == sum(after[k] for k in ("failed", "passed", "skipped")) == 3
                and 0 <= after["acceptance_passed"] <= after["acceptance"] == 1,
                "Incomplete test counts",
            )
            passed = (
                v["status"] == "passed"
                and after["passed"] == 3
                and after["acceptance_passed"] == 1
                and v["regressions"] == v["frozen_changes"] == 0
                and v["fixed"] == base["failed"] > 0
            )
            require(r["verified"] == passed == (r["outcome"] == "verified"), "Invalid repair verdict")
        calls = [c for r in group for c in r["calls"]]
        cost = Decimal(0)
        for c in calls:
            require(c["model"] == data["model"], "Model changed")
            at = datetime.fromisoformat(c["at"])
            require(
                (at - started).total_seconds() >= -2 and (finished - at).total_seconds() >= -2,
                "Bad timestamp",
            )
            require(
                all(count(c[k]) for k in ("prompt", "completion", "hit", "miss", "elapsed_ms"))
                and c["hit"] + c["miss"] == c["prompt"],
                "Invalid cache counts",
            )
            amount = (c["hit"] * rate[0] + c["miss"] * rate[1] + c["completion"] * rate[2]) / 1_000_000
            require(amount == Decimal(c["cost_cny"]), "Price mismatch")
            cost += amount
        paid += cost
        head = data["summary"][arm]
        passed = sum(r["verified"] for r in group)
        submitted = sum(r["submitted"] for r in group)
        require(
            (len(group), len(calls), passed, submitted)
            == (head["tasks"], head["calls"], head["verified"], head["submitted"]),
            "Summary mismatch",
        )
        require(
            cost == Decimal(head["cost_cny"])
            and (f"{cost / passed:.8f}" if passed else None) == head["per_verified_cny"],
            "Unit cost mismatch",
        )
        require(median(r["model_ms"] for r in group) == head["median_model_ms"], "Timing mismatch")
        for k in ("hit", "miss", "prompt", "completion"):
            require(sum(c[k] for c in calls) == head[k], "Token mismatch")
        cold = (head["prompt"] * rate[1] + head["completion"] * rate[2]) / 1_000_000
        result[arm] = dict(
            **head,
            zero_cache_cny=f"{cold:.8f}",
            per_task_cny=f"{cost / len(group):.8f}",
            cache_hit_pct=round(100 * head["hit"] / head["prompt"], 2),
        )
    require(
        paid == Decimal(data["cost_cny"]) <= Decimal(data["budget_cny"]), "Total charge or budget mismatch"
    )
    delta = data.get("account_delta_cny")
    return {
        "arms": result,
        "cost_cny": f"{paid:.8f}",
        "account_delta_cny": delta,
        "difference_cny": f"{Decimal(delta) - paid:.8f}" if delta is not None else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, default=CURRENT, nargs="?")
    args = parser.parse_args()
    data = json.loads(args.report.read_text(encoding="utf-8"))
    corpus = Path(__file__).with_name("repairs.json").read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(corpus).hexdigest() == data["fixture_sha256"], "Corpus changed")
    print(json.dumps(audit(data, json.loads(REFERENCE.read_text(encoding="utf-8"))), indent=2))


if __name__ == "__main__":
    main()

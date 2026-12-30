"""Audit the two live auto-entry runs as 30 pairs. Docker replay is opt-in; no model calls."""

import argparse
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.audit_multifile import audit  # noqa: E402
from bench.audit_preservation import read, replay_validated_cases, score, validate_replay  # noqa: E402
from bench.check_interfaces import ARCHIVE, GUARDS, PRESERVE, PRESERVE_ARCHIVE, SUITES  # noqa: E402
from bench.check_multifile import BASELINE, check  # noqa: E402
from bench.deepseek_usage import RATES, money  # noqa: E402
from bench.multifile_cases import CASES  # noqa: E402
from bench.multifile_metrics import LIMIT, RECOVERY_ARMS, SCOPE, UNIFIED, canonical  # noqa: E402

MAIN = BASELINE.with_name("v5-unified.json")
STRESS = BASELINE.with_name("v5-unified-stress.json")
CHECKS = BASELINE.with_name("v5-unified-checks.json")


def validated_cohort(reports, controls):
    """Keep the frozen 8 tests for all 30 pairs and the additional 6 for the same 9 tickets as before."""
    check(tuple(r["experiment"] for r in reports) == UNIFIED, "Expected both unified batches in order")
    usage = [audit(report, controls) for report in reports]
    check(reports[0]["tariff"] == reports[1]["tariff"], "Cannot mix rate periods")
    check(reports[0]["version"] == reports[1]["version"], "Versions differ")
    for archive, suites in ((ARCHIVE, SUITES), (PRESERVE_ARCHIVE, GUARDS)):
        previous = read(archive)
        check(
            previous["tests_sha256"] == canonical(suites) and previous["image"] == controls["image"],
            "Supplemental controls changed",
        )

    rows = [r for report in reports for r in report["rows"]]
    expected = {
        (c.id, s, arm) for c in CASES for s in ("regular", "repeat", "runbook") for arm in RECOVERY_ARMS
    }
    check(len(rows) == 60 and {(r["id"], r["scenario"], r["arm"]) for r in rows} == expected, "Wrong cohort")
    extra = [r for r in rows if r["id"] in GUARDS]
    check({(r["id"], r["scenario"]) for r in extra} == set(SCOPE), "Changed regression scope")
    keys = {r["patch_sha256"] for r in extra if "patch_sha256" in r}
    patches = {k: v for report in reports for k, v in report["candidates"].items() if k in keys}
    cohort = dict(experiment="unified-30", rows=extra, candidates=patches)
    return cohort, usage


def stringent(row, checks):
    # A missing proposal is a failure, never an empty failure list.
    return row["verified"] and (row["id"] not in GUARDS or score(row, checks) == [])


def metrics(rows, interrupted, checks, tariff):
    calls = [c for r in [*rows, *interrupted] for c in r["calls"]]
    cost = sum((Decimal(c["cost_cny"]) for c in calls), Decimal(0))
    usage = {k: sum(c[k] for c in calls) for k in ("hit", "miss", "completion")}
    _, uncached, output = RATES[tariff]
    fixed = sum(stringent(row, checks) for row in rows)
    failures = [
        label
        for row in rows
        if row["id"] in GUARDS
        for label in (score(row, checks) or [])
        if label.startswith(PRESERVE + " · ")
    ]
    return dict(
        tasks=len(rows),
        submitted=sum(r["submitted"] for r in rows),
        passed_8=sum(r["verified"] for r in rows),
        passed_strict=fixed,
        # Auto may finish normally with a text answer. A repair request still needs a patch.
        early_no_patch=sum(len(r["calls"]) < LIMIT and not r["submitted"] for r in rows),
        exhausted=sum(len(r["calls"]) == LIMIT and not r["submitted"] for r in rows),
        failed_submissions=sum(r["submitted"] and not stringent(r, checks) for r in rows),
        failed_extra=sum(r["verified"] and not stringent(r, checks) for r in rows),
        state_guided=sum(any(c["state_hint"] for c in r["calls"]) for r in rows),
        preservation_failures=dict(Counter(failures)),
        calls=len(calls),
        interrupted_calls=sum(len(r["calls"]) for r in interrupted),
        cost_cny=f"{cost:.8f}",
        per_fixed_cny=f"{cost / fixed:.8f}" if fixed else None,
        uncached_cny=money((usage["hit"] + usage["miss"]) * uncached + usage["completion"] * output),
        **usage,
    )


def compare(reports, controls, checks):
    cohort, usage = validated_cohort(reports, controls)
    validate_replay(cohort, controls, checks)
    rows = [r for report in reports for r in report["rows"]]
    stops = [s for report in reports for s in report.get("network_stops", [])]

    def group(predicate):
        selected = [r for r in rows if predicate(r)]
        paired = dict(both=0, gained=0, lost=0, neither=0)
        for first, second in zip(selected[::2], selected[1::2], strict=True):
            pair = {r["arm"]: stringent(r, checks) for r in (first, second)}
            if pair["before"]:
                paired["both" if pair["after"] else "lost"] += 1
            else:
                paired["gained" if pair["after"] else "neither"] += 1
        arms = {
            arm: metrics(
                [r for r in selected if r["arm"] == arm],
                [s for s in stops if predicate(s) and s["arm"] == arm],
                checks,
                reports[0]["tariff"],
            )
            for arm in RECOVERY_ARMS
        }
        return {**arms, "paired": paired}

    total = group(lambda _: True)
    check(
        sum(total[a]["calls"] for a in RECOVERY_ARMS) == sum(u["requests"] for u in usage)
        and sum(Decimal(total[a]["cost_cny"]) for a in RECOVERY_ARMS)
        == sum(Decimal(u["cost_cny"]) for u in usage),
        "Unallocated interrupted requests or cost",
    )
    return dict(
        usage=usage,
        all=total,
        orders=group(lambda r: r["id"] == "orders"),
        other=group(lambda r: r["id"] != "orders"),
        extended=group(lambda r: r["id"] in GUARDS),
        scenarios={
            key: group(lambda r, key=key: r["scenario"] == key) for key in ("regular", "repeat", "runbook")
        },
        tickets={
            f"{r['id']}/{r['scenario']}": group(
                lambda t, r=r: t["id"] == r["id"] and t["scenario"] == r["scenario"]
            )
            for r in rows[::2]
        },
    )


def table(totals):
    lines = [
        "| 工单 | 原 8 项 | 完整验收 | 调用次数 | 按量费用（元） |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    groups = {**totals["tickets"], "库存": totals["orders"], "合计": totals["all"]}
    for label, stats in groups.items():
        cells = []
        for field in ("passed_8", "passed_strict", "calls", "cost_cny"):
            cells.append(
                " → ".join(
                    str(stats[a][field]) + (f"/{stats[a]['tasks']}" if field.startswith("passed") else "")
                    for a in RECOVERY_ARMS
                )
            )
        lines.append("| " + " | ".join([label, *cells]) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=MAIN)
    parser.add_argument("--stress", type=Path, default=STRESS)
    parser.add_argument("--checks", type=Path, default=CHECKS)
    parser.add_argument("--replay", action="store_true", help="Rerun all 14 tests for the 9 extended pairs")
    parser.add_argument("--record", action="store_true", help="Write new replay evidence without overwriting")
    parser.add_argument("--table", action="store_true")
    args = parser.parse_args()
    if args.record and (not args.replay or args.checks.exists()):
        parser.error("--record needs --replay and a fresh checks path")
    reports, controls = [read(args.main), read(args.stress)], read(BASELINE)
    if args.replay:
        cohort, _ = validated_cohort(reports, controls)
        results = replay_validated_cases(cohort, controls)
    else:
        results = read(args.checks)
    totals = compare(reports, controls, results)
    if args.record:
        with args.checks.open("x", encoding="utf8") as file:
            print(json.dumps(results, ensure_ascii=False, indent=2), file=file)
    elif args.replay:
        check(results == read(args.checks), "Replay differs from archive")
    print(table(totals) if args.table else json.dumps(totals, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

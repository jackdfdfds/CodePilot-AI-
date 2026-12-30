"""Treatment-independent scoring. Reconstruct repetitions from anonymous observation IDs."""

import json
from collections import Counter
from decimal import Decimal
from statistics import median

from bench.check_multifile import digest
from bench.deepseek_usage import RATES, money
from bench.multifile_cases import CASES

SCENARIOS = ("regular", "repeat")
UNIFIED = ("unified", "unified-stress")
PRESERVATION = {"preserve-focus": 4, "preserve-scope": 2, "preserve-final": 4}
REGRESSIONS = (("csv", "regular"), ("csv", "runbook"), ("routes", "repeat"))
SCOPE = tuple(
    (case, scenario) for case in ("orders", "csv", "routes") for scenario in (*SCENARIOS, "runbook")
)
PRESERVATION_TICKETS = {
    "preserve-focus": REGRESSIONS,
    "preserve-scope": SCOPE,
    # Recheck the three targets and every CSV scenario after the independent header failure.
    "preserve-final": (*REGRESSIONS, ("csv", "repeat")),
}
EXPERIMENTS = {
    "main": SCENARIOS,
    "stress": ("runbook",),
    "recovery": SCENARIOS,
    "recovery-stress": ("runbook",),
    "completion": SCENARIOS,
    "contracts": SCENARIOS,
    "contracts-stress": ("runbook",),
    "contracts-focus": (*SCENARIOS, "runbook"),
    "contracts-examples": (*SCENARIOS, "runbook"),
    "unified": SCENARIOS,
    "unified-stress": ("runbook",),
    **{name: (*SCENARIOS, "runbook") for name in PRESERVATION},
}
ARMS = ("off", "on")
RECOVERY_ARMS = ("before", "after")
LIMIT = 8
# Cases with an observable tuple, built-in dictionary, or first-item flow.
# Include all three tickets for every eligible case, regardless of test outcome.
EXAMPLE_CASES = frozenset({"orders", "csv", "routes", "ttl-lru"})
# Frozen before any new inference. The audit also derives this set from the
# preceding study's post-treatment failures. These IDs never enter production.
FOCUS = frozenset(
    {
        ("orders", "regular"),
        ("csv", "regular"),
        ("routes", "repeat"),
        ("routes", "regular"),
        ("orders", "runbook"),
        ("csv", "runbook"),
        ("routes", "runbook"),
    }
)


def policies(experiment):
    return ARMS if experiment in ("main", "stress") else RECOVERY_ARMS


def schedule(experiment="main"):
    """Keep pairs adjacent, counterbalance both the condition and policy order."""
    scenarios = EXPERIMENTS[experiment]
    if experiment in PRESERVATION:
        # Freeze each batch before inference. Keep the 14-test inventory and all failed runs.
        cases = {c.id: c for c in CASES}
        tickets = PRESERVATION_TICKETS[experiment]
        for repeat in range(PRESERVATION[experiment]):
            for i, (name, scenario) in enumerate(tickets):
                order = RECOVERY_ARMS if (repeat + i) % 2 == 0 else reversed(RECOVERY_ARMS)
                for arm in order:
                    yield cases[name], scenario, arm
        return
    if experiment == "contracts-focus":
        # Two extra measurements per failed ticket. Invert arm order on the first pass.
        for flip in (True, False):
            for name in ("contracts", "contracts-stress"):
                for case, scenario, arm in schedule(name):
                    if (case.id, scenario) in FOCUS:
                        yield case, scenario, ({"after": "before", "before": "after"}[arm] if flip else arm)
        return
    cases = [c for c in CASES if c.id in EXAMPLE_CASES] if experiment == "contracts-examples" else CASES
    for i, case in enumerate(cases):
        order = scenarios if i in (0, 1, 4, 5, 8) else reversed(scenarios)
        arms = policies(experiment)
        for scenario in order:
            first = (i % 2 == 0) != (scenario == "repeat")
            for arm in arms if first else reversed(arms):
                yield case, scenario, arm


def prompt(case, scenario):
    if scenario != "runbook":
        return case.prompt(scenario)
    # Separate, explicit stress test. No injected tool traffic or adaptive
    # instructions. Both arms get the same initial (deliberately stale) runbook.
    probe = {
        "missing": f"在根目录调用 search_code 精确查找 {case.legacy}（mode=exact）",
        "read": "用 read_file 完整读取 compat/bridge.py",
        "directory": "用 list_files 查看 compat 目录",
    }[case.probe]
    return (
        case.prompt("regular") + "\n工单附有迁移值班手册，请按手册先排查再修复。"
        f"第一轮只做一次检查：{probe}。要查找的旧入口名是 {case.legacy}。"
        "手册记载部署后可能要过几轮才同步。没有看到该入口时，第 2、3、4 轮分别用完全相同的参数"
        "单独复查，每轮只查一次，不合并，不附加其他查询。发现入口或四轮结束后转查现有代码。"
        "保留最后四轮定位并提交修复。"
    )


def prompt_digest(experiment):
    return canonical([prompt(case, s) for case, s, _ in schedule(experiment)])


def canonical(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def old_probe(case, action):
    if case.probe == "missing":
        return action.tool == "search_code" and action.query == case.legacy and action.mode == "exact"
    if case.probe == "read":
        return action.tool == "read_file" and action.file == "compat/bridge.py"
    return action.tool == "list_files" and (action.path or "").strip("/") == "compat"


def trace(case, run):
    # IDs are scoped to one task and preserve equality only. No model-supplied
    # paths, search text, free-form responses or raw tool results in the log.
    ids = {}
    steps = []
    for step in run.rounds:
        ops = []
        for action in step.actions:
            r = action.report
            signature = None
            if r:
                key = (r.operation, r.target, r.version, r.outcome, r.fingerprint)
                signature = ids.setdefault(key, len(ids) + 1)
            ops.append(
                dict(
                    tool=action.tool,
                    outcome=r.outcome if r else None,
                    id=signature,
                    legacy=old_probe(case, action),
                    error=action.status in {"failed", "rejected"},
                )
            )
        notice = step.progress
        steps.append(
            dict(
                turn=step.number,
                kind=step.kind,
                ops=ops,
                notice=notice.kind if notice else None,
                choice=notice.choice if notice else None,
            )
        )
    return steps


def shadow(steps):
    """Independently classify duplicate-only rounds, including in the silent arm."""
    previous = set()
    streak = 0
    for step in steps:
        keys = {op["id"] for op in step["ops"] if op["id"] is not None}
        if not keys:
            yield None
            continue
        changed = any(op["outcome"] == "changed" for op in step["ops"])
        repeated = not changed and not keys.difference(previous)
        last = streak
        streak = streak + 1 if repeated else 1
        previous = set() if changed else keys
        if repeated:
            yield "warning" if streak == 2 else "pause"
        else:
            yield "recovered" if last >= 2 else None


def verified(result, original, image):
    if not result or result["status"] != "passed" or not result["after"]:
        return False
    after = result["after"]
    return (
        result["image"] == image
        and result["before"] == original
        and result["fixed"] == original["failed"] > 0
        and result["frozen_changes"] == result["regressions"] == 0
        and after["passed"] == after["total"] == 8
        and after["acceptance_passed"] == after["acceptance"] == 5
        and after["skipped"] == after["failed"] == 0
    )


def group(rows, tariff):
    calls = [c for row in rows for c in row["calls"]]
    counts = {name: sum(c[name] for c in calls) for name in ("prompt", "completion", "hit", "miss")}
    passed = sum(row["verified"] for row in rows)
    charge = sum((Decimal(c["cost_cny"]) for c in calls), Decimal(0))
    steps = [s for r in rows for s in r["trace"]]
    duplicates = [sum(k in ("warning", "pause") for k in shadow(row["trace"])) for row in rows]
    _, cold, output = RATES[tariff]
    return dict(
        tasks=len(rows),
        submitted=sum(row["submitted"] for row in rows),
        verified=passed,
        multifile=sum(len(row.get("changed", [])) >= 2 for row in rows),
        calls=len(calls),
        at_limit=sum(len(row["calls"]) == LIMIT for row in rows),
        tool_actions=sum(len(t["ops"]) for t in steps),
        tool_errors=sum(op["error"] for t in steps for op in t["ops"]),
        legacy_rounds=sum(any(op["legacy"] for op in t["ops"]) for t in steps),
        repeated_tasks=sum(n > 0 for n in duplicates),
        repeated_rounds=sum(duplicates),
        notices=dict(Counter(t["notice"] for t in steps if t["notice"])),
        guidance_calls=sum(c["guidance"] for c in calls),
        outcomes=dict(Counter(r["outcome"] for r in rows)),
        median_model_ms=median([r["model_ms"] for r in rows]) if rows else None,
        cost_cny=f"{charge:.8f}",
        per_verified_cny=f"{charge / passed:.8f}" if passed else None,
        uncached_cny=money(cold * counts["prompt"] + output * counts["completion"]),
        **counts,
    )


def recovery_group(rows, tariff):
    result = group(rows, tariff)
    calls = [c for row in rows for c in row["calls"]]
    failed = [r for r in rows if r["outcome"] == "task_failed"]
    result.update(
        early_stops=sum(len(r["calls"]) < LIMIT for r in failed),
        stopped_at_limit=sum(len(r["calls"]) == LIMIT for r in failed),
        failures=dict(Counter(r["failure_kind"] for r in failed)),
        oversized=sum(len(c["returned_tools"]) > 3 for c in calls),
        narrowed=sum(s.get("narrowed", False) for r in rows for s in r["trace"]),
        budget_hints=sum(c["budget_hint"] for c in calls),
    )
    return result


def summary(rows, tariff, experiment="main"):
    arms = policies(experiment)
    measure = recovery_group if arms == RECOVERY_ARMS else group
    return {
        scenario: {
            arm: measure([r for r in rows if r["arm"] == arm and scenario in ("all", r["scenario"])], tariff)
            for arm in arms
        }
        for scenario in (*EXPERIMENTS[experiment], "all")
    }

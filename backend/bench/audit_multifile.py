"""Audit the paired study locally. Only --replay runs the synthetic code, in isolated Docker."""

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.check_multifile import BASELINE, check, inventory, validate  # noqa: E402
from bench.deepseek_usage import MODEL, PRICE_URL, RATES, money  # noqa: E402
from bench.live_multifile import PARAMETERS, PINNED, parameters  # noqa: E402
from bench.multifile_cases import CASES, NAMES  # noqa: E402
from bench.multifile_metrics import (  # noqa: E402
    EXAMPLE_CASES,
    EXPERIMENTS,
    FOCUS,
    LIMIT,
    PRESERVATION,
    PRESERVATION_TICKETS,
    RECOVERY_ARMS,
    UNIFIED,
    canonical,
    policies,
    prompt_digest,
    recovery_group,
    schedule,
    shadow,
    summary,
)
from codepilot.catalog import sensitive  # noqa: E402
from codepilot.progress import ProgressTracker  # noqa: E402
from codepilot.schema import ToolReport, Verification  # noqa: E402
from codepilot.verification import compare, counts, docker_cli, run_suite  # noqa: E402

CURRENT = BASELINE.with_name("v5-multifile.json")
STRESS = BASELINE.with_name("v5-multifile-stress.json")
RECOVERY = BASELINE.with_name("v5-recovery.json")
RECOVERY_STRESS = BASELINE.with_name("v5-recovery-stress.json")
COMPLETION = BASELINE.with_name("v5-completion.json")
PILOT = BASELINE.with_name("v5-completion-pilot.json")
COMPLETION_STRESS = BASELINE.with_name("v5-completion-stress.json")
COMPLETION_FOCUS = BASELINE.with_name("v5-completion-focus.json")
COMPLETION_EXAMPLES = BASELINE.with_name("v5-completion-examples.json")
PROBES = {"missing": "search_code", "read": "read_file", "directory": "list_files"}
# One first provider request per ticket, in schedule order. Captured without
# inference through POST /api/runs at 9d505b7 with the same temperature override.
UNIFIED_INPUTS = {
    "unified": "c44be6a8b8ab54e12f585584ff3528cacfaa58d293e6932d593dd243166a3b7a",
    "unified-stress": "3fbd41617c97287037445106f5e2110e527e5d0c019d6266cb3f6ab3c14af506",
}


def nonnegative(n):
    return type(n) is int and n >= 0


def audit_trace(row):
    calls = row["calls"]
    steps = row["trace"]
    check(0 < len(calls) == len(steps) <= LIMIT, "Trace length mismatch")
    expected = list(shadow(steps))
    tracker = ProgressTracker()
    ids = {}
    awaiting = False
    changed = False
    for turn, (step, call, state) in enumerate(zip(steps, calls, expected, strict=True), 1):
        check(step["turn"] == turn and step["kind"] in ("analysis", "summary"), "Incorrect turn")
        check(call["guidance"] is (awaiting and step["kind"] == "analysis"), "Hint delivery mismatch")
        if step["kind"] == "analysis":
            awaiting = False
        else:
            check(not step["ops"], "Unexpected summary actions")
        reports = []
        for op in step["ops"]:
            token = op["id"]
            check(type(op["legacy"]) is bool and type(op["error"]) is bool, "Action flag")
            check(not op["legacy"] or op["tool"] in PROBES.values(), "Unexpected legacy probe")
            check(nonnegative(token) and 1 <= token <= len(ids) + 1, "Invalid observation ID")
            item = (op["tool"], op["outcome"], op["legacy"], op["error"])
            check(ids.setdefault(token, item) == item, "Observation identity mismatch")
            check(op["error"] == (op["outcome"] in ("error", "denied")), "Incorrect action outcome")
            if op["outcome"] == "changed":
                check(
                    op["tool"] == "propose_patch" and turn == len(steps) and len(step["ops"]) == 1,
                    "Premature or duplicate proposal",
                )
                changed = True
            reports.append(
                ToolReport(
                    operation=op["tool"],
                    target=str(token),
                    version="1",
                    outcome=op["outcome"],
                    summary="",
                    fingerprint=str(token),
                )
            )
        notice = tracker.check(reports)
        check((notice.kind if notice else None) == state, "Offline tracker differs from production")
        shown = None if row["arm"] == "off" else state
        check(step["notice"] == shown, "Incorrect live notification")
        check(step["choice"] == ("continue" if shown == "pause" else None), "Unexpected decision")
        if shown in ("warning", "pause"):
            awaiting = True
    check(changed is row["submitted"], "Submission inconsistent with actions")


def audit_recovery(row, *, completion=False):
    """Compare the metered response shape with what the agent actually processed."""
    improved = completion or row["arm"] == "after"
    pending = False
    lookups = {"read_file", "list_files", "search_code"}
    for turn, (step, call) in enumerate(zip(row["trace"], row["calls"], strict=True), 1):
        main = step["kind"] == "analysis"
        left = LIMIT - turn + 1
        check(call["budget_hint"] is (improved and main and 2 <= left <= 4), "Budget hint mismatch")
        check(call["batch_hint"] is (main and pending), "Omitted batch hint mismatch")
        returned = call["returned_tools"]
        check(
            type(call["streamed"]) is bool
            and call["finish"] in {"tool_calls", "stop", "length", "other"}
            and isinstance(returned, list)
            and set(returned) <= lookups | {"propose_patch", "other"},
            "Unexpected response shape",
        )
        ops = step["ops"]
        check(len(ops) <= 3, "Tool execution cap exceeded")
        narrowed = len(returned) > 3 and bool(ops)
        check(step["narrowed"] is narrowed, "Narrowing trace mismatch")
        if narrowed:
            check(
                improved
                and left > 1
                and len(returned) <= 6
                and set(returned) <= lookups
                and len(ops) == 3
                and not any(op["error"] for op in ops),
                "Illegal recovery",
            )
        if ops:
            check(
                len(ops) == min(len(returned), 3)
                and all(
                    op["tool"] == name or (name == "read_file" and op["tool"] == "list_files")
                    for op, name in zip(ops, returned[:3], strict=True)
                ),
                "Planned tools differ from model response",
            )
        elif returned:
            check(turn == len(row["calls"]) and row["outcome"] == "task_failed", "Dropped tool response")
        if main:
            pending = narrowed
    check(not pending, "Batch was not followed up")
    failed = row["outcome"] == "task_failed"
    check(failed == ("failure_kind" in row), "Failure classification mismatch")
    if failed and len(returned) > 3 and not improved:
        expected = "tool_format" if call["streamed"] else "tool_scope"
        check(row["failure_kind"] == expected, "Incorrect legacy overflow classification")


def audit_completion(
    row, *, contracts=False, examples=False, preserve=False, header_checks=False, unified=False
):
    """Reconstruct which prompts should contain each hint from the prior approved actions."""
    improved = row["arm"] == "after"
    enabled = preserve or improved
    approved = set()
    retry = False
    for turn, (step, call) in enumerate(zip(row["trace"], row["calls"], strict=True), 1):
        main = step["kind"] == "analysis"
        active = enabled and main and turn > 1
        check(call["interface_hint"] is (active and len(approved) >= 2), "Interface hint mismatch")
        if contracts:
            check(
                type(call.get("contract_hint")) is bool
                and (not call["contract_hint"] or call["interface_hint"]),
                "Contract hint mismatch",
            )
        if examples:
            check(
                type(call.get("example_hint")) is bool
                and (not call["example_hint"] or (enabled and call.get("contract_hint"))),
                "Example hint mismatch",
            )
        else:
            check("example_hint" not in call, "Example outside its cohort")
        for key, family in (("record_hint", "csv"), ("segment_hint", "routes")):
            if preserve:
                eligible = (unified or improved) and row["id"] == family and call.get("example_hint")
                check(
                    type(call.get(key)) is bool and (not call[key] or eligible), "Preservation hint mismatch"
                )
            else:
                check(key not in call, "Preservation hint outside its cohort")
        if header_checks:
            eligible = (unified or improved) and row["id"] == "csv" and call.get("example_hint")
            check(
                type(call.get("header_hint")) is bool and (not call["header_hint"] or eligible),
                "Header hint mismatch",
            )
        else:
            check("header_hint" not in call, "Header hint outside its cohort")
        check(call["retry_hint"] is (active and retry), "Retry hint mismatch")
        check(call["last_lookup_hint"] is (active and turn == LIMIT - 1), "Last lookup hint mismatch")
        check(call["final_hint"] is (not unified and active and turn == LIMIT), "Final hint mismatch")
        if unified:
            check(call.get("auto_system") is main, "Unexpected unified system instruction")
            check(call.get("auto_final") is (main and turn == LIMIT), "Unified final hint mismatch")
            # For this frozen project the only example is the dict passed to the
            # ledger. Both the example and the state note fit for every read order.
            eligible = improved and row["id"] == "orders" and call["example_hint"]
            check(call.get("state_hint") is eligible, "State hint inconsistent with visible examples")
        else:
            check(not {"state_hint", "auto_final", "auto_system"}.intersection(call), "Mixed protocols")
        if not main:
            check("rejection" not in step, "Proposal during summary")
            continue
        retry = False
        for op in step["ops"]:
            if op["tool"] == "read_file" and op["outcome"] == "data":
                token = op.get("read_id")
                check(type(token) is int and 1 <= token <= len(approved) + 1, "Invalid read identity")
                approved.add(token)
            else:
                check("read_id" not in op, "Non-read action treated as evidence")
            retry |= op["tool"] == "propose_patch" and op["error"]
        rejected = retry or (turn == len(row["calls"]) and row.get("failure_kind") == "proposal_rejected")
        check(("rejection" in step) == rejected, "Proposal rejection mismatch")
        if rejected:
            check(call["returned_tools"] == ["propose_patch"], "Rejected non-proposal")
            allowed = {"overlap", "read_range", "unread", "schema", "other"}
            allowed.update(
                ("unmatched", "ambiguous", "unchanged")
                if enabled
                else ("unmatched_or_ambiguous", "invalid_replace")
            )
            check(step["rejection"] in allowed, "Invalid rejection category")


def audit_verdict(row, case, controls, candidates):
    key = row.get("patch_sha256")
    result = row.get("verification")
    if not result:
        expected = {"scope_violation"} if row["submitted"] else {"task_failed", "no_patch"}
        check(
            row["outcome"] in expected and row["verified"] is False and not key and "changed" not in row,
            "Missing verification",
        )
        return
    check(row["submitted"] and result["image"] == controls["image"], "Submission or image mismatch")
    patch = candidates[key]
    check(canonical(patch) == key and sorted(patch) == row["changed"], "Candidate hash mismatch")
    check(patch and patch.keys() <= case.files.keys(), "Patch outside task scope")
    original = case.tree()
    check(
        all(
            isinstance(v, str)
            and len(v.encode()) <= 100_000
            and not sensitive(v, None)
            and v.encode() != original[name]
            for name, v in patch.items()
        ),
        "Invalid synthetic source",
    )
    before = controls["cases"][case.id]["original"]
    check(result["before"] == before and result["frozen_changes"] == 0, "Wrong starting state")
    after = result["after"]
    if after is None:
        check(
            row["verified"] is False
            and row["outcome"] == "insufficient_evidence"
            and result["status"] == "unverified",
            "Incomplete evidence",
        )
        return
    check(
        all(nonnegative(n) for n in after.values())
        and after["passed"] + after["failed"] + after["skipped"] == after["total"] == 8
        and after["acceptance_passed"] <= after["acceptance"] == 5
        and 0 <= after["passed"] - after["acceptance_passed"] <= 3,
        "Test totals mismatch",
    )
    fixed, regressions = result["fixed"], result["regressions"]
    check(
        nonnegative(fixed)
        and nonnegative(regressions)
        and fixed <= before["failed"]
        and regressions <= before["passed"],
        "Invalid test deltas",
    )
    if not after["skipped"]:
        check(after["passed"] == before["passed"] + fixed - regressions, "Inconsistent test deltas")
    check(len(result["failures"]) == min(5, after["failed"]), "Failure inventory mismatch")
    labels = {f"{path} · {test}" for path, test in inventory(case)}
    check(
        len(set(result["failures"])) == len(result["failures"]) and set(result["failures"]) <= labels,
        "Unexpected failed test name",
    )
    passed = (
        after["passed"] == 8
        and fixed == before["failed"] > 0
        and not regressions
        and after["acceptance_passed"] == 5
    )
    expected = "passed" if passed else "failed" if after["failed"] else "unverified"
    outcome = {"passed": "verified", "failed": "tests_failed", "unverified": "insufficient_evidence"}
    check(
        result["status"] == expected and row["verified"] is passed and row["outcome"] == outcome[expected],
        "Incorrect test verdict",
    )


def audit(data, controls, *, checkpoint=False, pending_write=False):
    validate(controls)
    check(not pending_write or checkpoint, "Expected a pending checkpoint")
    check(
        data["mode"] == "paired-live"
        and data["complete"] is (not checkpoint)
        and ("interrupted" in data) == (checkpoint and not pending_write),
        "Incomplete experiment",
    )
    check(
        data["corpus_sha256"] == controls["corpus_sha256"] and data["image"] == controls["image"],
        "Unexpected corpus or image",
    )
    experiment = data.get("experiment", "main")
    unified = experiment in UNIFIED
    check(
        data["parameters"] == parameters(experiment) and data["model"] == MODEL, "Wrong experiment protocol"
    )
    tariff = data["tariff"]
    rates = [Decimal(n) for n in data["cny_per_million"]]
    check(
        data["price_url"] == PRICE_URL and rates == [Decimal(n) / 100 for n in RATES[tariff]],
        "Tariff mismatch",
    )
    start = datetime.fromisoformat(data["started_at"])
    end = datetime.now(timezone.utc) if checkpoint else datetime.fromisoformat(data["finished_at"])
    actual = data["rows"]
    check(experiment in EXPERIMENTS, "Unknown experiment")
    if experiment in PINNED:
        check(data["prompt_sha256"] == prompt_digest(experiment) == PINNED[experiment], "Changed prompts")
    plan = list(schedule(experiment))
    size = len(CASES) * len(EXPERIMENTS[experiment]) * 2
    if experiment == "contracts-focus":
        size = 4 * len(FOCUS)
    elif experiment == "contracts-examples":
        size = 6 * len(EXAMPLE_CASES)
    elif experiment in PRESERVATION:
        cohort = PRESERVATION_TICKETS[experiment]
        size = 2 * len(cohort) * PRESERVATION[experiment]
    # The last row is saved before the completion flag. A failed rename at that
    # point needs only publication, while a connect failure still needs a task.
    if pending_write:
        valid_size = 0 < len(actual) <= size
    else:
        valid_size = len(actual) < size if checkpoint else len(actual) == size
    check(len(plan) == size and valid_size, "Missing trial")
    charge = Decimal(0)
    prompts = {}
    for row, (case, scenario, arm) in zip(actual, plan[: len(actual)], strict=True):
        check((row["id"], row["scenario"], row["arm"]) == (case.id, scenario, arm), "Unmatched pair or order")
        check(row["probe"] == (case.probe if scenario != "regular" else None), "Probe mismatch")
        if unified:
            check(row.get("intent") == "auto", "Wrong intent for unified trial")
        for step in row["trace"]:
            for op in step["ops"]:
                check(not op["legacy"] or op["tool"] == PROBES[case.probe], "Unexpected probe operation")
        audit_trace(row)
        if arm in RECOVERY_ARMS:
            preserve = experiment in PRESERVATION or unified
            completion = experiment == "completion" or experiment.startswith("contracts") or preserve
            audit_recovery(row, completion=completion)
            if completion:
                audit_completion(
                    row,
                    contracts=experiment.startswith("contracts") or preserve,
                    examples=experiment == "contracts-examples" or preserve,
                    preserve=preserve,
                    header_checks=experiment == "preserve-final" or unified,
                    unified=unified,
                )
        audit_verdict(row, case, controls, data["candidates"])
        first = row["calls"][0]["request_sha256"]
        check(prompts.setdefault((case.id, scenario), first) == first, "Initial requests differ within pair")
    distinct = len({(case.id, s) for case, s, _ in plan[: len(actual)]})
    check(len(set(prompts.values())) == distinct, "Unexpectedly duplicated prompt")
    if unified and len(actual) == size:
        check(canonical(list(prompts.values())) == UNIFIED_INPUTS[experiment], "Changed unified input")
    stops = list(data.get("network_stops", []))
    if checkpoint and not pending_write:
        stops.append(dict(data["interrupted"], position=len(actual)))
    last = 0
    for stop in stops:
        pos = stop["position"]
        check(nonnegative(pos) and last <= pos <= len(actual) and pos < size, "Invalid interruption position")
        case, scenario, arm = plan[pos]
        check(
            (stop["id"], stop["scenario"], stop["arm"]) == (case.id, scenario, arm)
            and stop["reason"] in ("ConnectError", "ConnectTimeout")
            and len(stop["calls"]) < LIMIT,
            "Unexpected interruption",
        )
        if stop["calls"] and pos < len(actual):
            check(
                stop["calls"][0]["request_sha256"] == actual[pos]["calls"][0]["request_sha256"],
                "Changed restart input",
            )
        last = pos
    saved = data.get("save_stops", [])
    check(
        all(nonnegative(n) and 0 < n <= len(actual) for n in saved) and saved == sorted(set(saved)),
        "Invalid pending save position",
    )
    past = data.get("network_stops", [])
    if past or saved:
        prefix = actual[: max([0, *saved, *(s["position"] for s in past)])]
        offset = sum(Decimal(c["cost_cny"]) for r in [*prefix, *past] for c in r["calls"])
        check(Decimal(data["balance_base_cny"]) == offset, "Incorrect restart balance offset")
    else:
        check("balance_base_cny" not in data, "Unexplained restart balance offset")
    for row in [*actual, *stops]:
        for c in row["calls"]:
            check(
                c["model"] == MODEL and re.fullmatch("[0-9a-f]{64}", c["request_sha256"]), "Unexpected call"
            )
            at = datetime.fromisoformat(c["at"])
            check((at - start).total_seconds() >= -2 and (end - at).total_seconds() >= -2, "Time outside run")
            check(
                all(nonnegative(c[k]) for k in ("elapsed_ms", "prompt", "hit", "miss", "completion"))
                and c["miss"] + c["hit"] == c["prompt"]
                and c["completion"] <= PARAMETERS["output_limit"],
                "Incorrect usage",
            )
            cost = (c["hit"] * rates[0] + c["miss"] * rates[1] + c["completion"] * rates[2]) / 1_000_000
            check(cost == Decimal(c["cost_cny"]), "Incorrect price")
            charge += cost
    check(
        data["candidates"].keys() == {r["patch_sha256"] for r in actual if "patch_sha256" in r},
        "Unreferenced candidate",
    )
    check(
        charge == Decimal(data["cost_cny"]) <= Decimal(data["budget_cny"]) <= 1, "Incorrect total or budget"
    )
    check(data["summary"] == summary(actual, tariff, experiment), "Incorrect summary")
    for sample in data.get("balance_samples", []):
        check(
            set(sample) == {"at", "delta_cny"}
            and datetime.fromisoformat(sample["at"]) >= end
            and Decimal(sample["delta_cny"]).is_finite(),
            "Invalid account sample",
        )
    return dict(
        tasks=len(actual),
        pairs=len(actual) // 2,
        requests=sum(len(r["calls"]) for r in [*actual, *stops]),
        interrupted_requests=sum(len(r["calls"]) for r in stops),
        verified=sum(r["verified"] for r in actual),
        unique_patches=len(data["candidates"]),
        cost_cny=f"{charge:.8f}",
    )


def matched_outcomes(rows):
    transitions = dict(both=0, gained=0, lost=0, neither=0)
    overflows = dict(pairs=0, submitted_after=0, verified_after=0)
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        pre, post = (a, b) if a["arm"] == "before" else (b, a)
        if pre["verified"]:
            key = "both" if post["verified"] else "lost"
        else:
            key = "gained" if post["verified"] else "neither"
        transitions[key] += 1
        if any(len(c["returned_tools"]) > 3 for c in pre["calls"]) and any(
            t["narrowed"] for t in post["trace"]
        ):
            overflows["pairs"] += 1
            overflows["submitted_after"] += int(post["submitted"])
            overflows["verified_after"] += int(post["verified"])
    return dict(paired=transitions, both_oversized=overflows)


def compare_recovery(main, stress, controls):
    """Combine matched cohorts without treating their tariff or cache hit rates as identical."""
    for data, name in ((main, "recovery"), (stress, "recovery-stress")):
        check(data.get("experiment") == name, "Wrong recovery cohort")
        audit(data, controls)
    check(main["version"] == stress["version"], "Different recovery builds")
    rows = [*main["rows"], *stress["rows"]]
    groups = {}
    for arm in RECOVERY_ARMS:
        tasks = [row for row in rows if row["arm"] == arm]
        group = recovery_group(tasks, "peak")
        hit, miss, output = RATES["peak"]
        peak = hit * group["hit"] + miss * group["miss"] + output * group["completion"]
        group["peak_cny"] = money(peak)
        group["peak_per_verified_cny"] = (
            f"{Decimal(money(peak)) / group['verified']:.8f}" if group["verified"] else None
        )
        narrowed = [r for r in tasks if any(t["narrowed"] for t in r["trace"])]
        group["narrowed_tasks"] = len(narrowed)
        group["verified_after_narrowing"] = sum(r["verified"] for r in narrowed)
        groups[arm] = group
    return dict(
        groups=groups,
        **matched_outcomes(rows),
        primary=matched_outcomes(main["rows"]),
        stress=matched_outcomes(stress["rows"]),
        calls=sum(g["calls"] for g in groups.values()),
        cost_cny=f"{sum(Decimal(g['cost_cny']) for g in groups.values()):.8f}",
        unique_patches=len(set(main["candidates"]) | set(stress["candidates"])),
    )


def completion_outcomes(rows, tariff):
    """Keep a reached request limit distinct from an exhausted task without a proposal."""
    result = {"paired": matched_outcomes(rows)["paired"]}
    for arm in RECOVERY_ARMS:
        tasks = [r for r in rows if r["arm"] == arm]
        group = recovery_group(tasks, tariff)
        checks = [r["verification"]["after"] for r in tasks if r.get("verification", {}).get("after")]
        group.update(
            no_proposal_at_limit=sum(not r["submitted"] and len(r["calls"]) == LIMIT for r in tasks),
            hidden_failures=sum(v["acceptance_passed"] < v["acceptance"] for v in checks),
            public_failures=sum(v["passed"] - v["acceptance_passed"] < 3 for v in checks),
            rejection_categories=dict(
                Counter(s["rejection"] for r in tasks for s in r["trace"] if "rejection" in s)
            ),
            reminders={
                name: sum(c[name] for r in tasks for c in r["calls"])
                for name in ("interface_hint", "retry_hint", "last_lookup_hint", "final_hint")
            },
            contract_tasks=sum(any(c.get("contract_hint") for c in r["calls"]) for r in tasks),
            example_tasks=sum(any(c.get("example_hint") for c in r["calls"]) for r in tasks),
        )
        result[arm] = group
    return result


def compare_completion(main, stress, focus, controls):
    """Confirm the exact historical cohort and report the extra repeats separately."""
    prior = [json.loads(path.read_text(encoding="utf8")) for path in (RECOVERY, RECOVERY_STRESS)]
    compare_recovery(*prior, controls)
    old = {(r["id"], r["scenario"]): r for d in prior for r in d["rows"] if r["arm"] == "after"}
    missed = {key for key, row in old.items() if not row["verified"]}
    check(missed == FOCUS, "Focus cohort differs from the preceding failures")
    exhausted = {k for k in missed if not old[k]["submitted"] and len(old[k]["calls"]) == LIMIT}
    hidden = {
        k for k in missed if old[k].get("verification", {}).get("after", {}).get("acceptance_passed", 5) < 5
    }
    check(len(exhausted) == 2 and len(hidden) == 5 and exhausted | hidden == missed, "Unexpected failure mix")
    reports = (main, stress, focus)
    for data, name in zip(reports, ("contracts", "contracts-stress", "contracts-focus"), strict=True):
        check(data.get("experiment") == name, "Wrong completion cohort")
        audit(data, controls)
        check(
            data["tariff"] == main["tariff"] and data["version"] == main["version"],
            "Different builds or tariffs",
        )
        for row in data["rows"]:
            previous = old[row["id"], row["scenario"]]["calls"][0]
            check(row["calls"][0]["request_sha256"] == previous["request_sha256"], "Historical input changed")
    chronological = sorted(reports, key=lambda d: d["started_at"])
    for first, second in pairwise(chronological):
        check(
            datetime.fromisoformat(first["finished_at"]) <= datetime.fromisoformat(second["started_at"]),
            "Overlapping live reports",
        )
    full = [*main["rows"], *stress["rows"]]
    extra = focus["rows"]
    measured = [*full, *extra]
    interrupted = [c for d in reports for stop in d.get("network_stops", []) for c in stop["calls"]]

    def select(rows, keys):
        return completion_outcomes([r for r in rows if (r["id"], r["scenario"]) in keys], main["tariff"])

    targets = []
    for key in sorted(missed):
        rows = [r for r in measured if (r["id"], r["scenario"]) == key]
        target = dict(id=key[0], scenario=key[1], previous="budget" if key in exhausted else "hidden")
        for arm in RECOVERY_ARMS:
            attempts = [r for r in rows if r["arm"] == arm]
            check(len(attempts) == 3, "Wrong number of attempts per ticket")
            stats = recovery_group(attempts, main["tariff"])
            target[arm] = dict(
                results=[r["outcome"] for r in attempts],
                verified=stats["verified"],
                calls=stats["calls"],
                cost_cny=stats["cost_cny"],
            )
        targets.append(target)

    return dict(
        full=select(full, old),
        original_seven=select(full, missed),
        remaining=select(full, old.keys() - missed),
        extra=select(extra, missed),
        all_seven=select(measured, missed),
        former_budget=select(measured, exhausted),
        former_hidden=select(measured, hidden),
        targets=targets,
        calls=sum(len(r["calls"]) for r in measured) + len(interrupted),
        interrupted_requests=len(interrupted),
        interrupted_cny=f"{sum(Decimal(c['cost_cny']) for c in interrupted):.8f}",
        proposals=sum(r["submitted"] for r in measured),
        unique_patches=len(set().union(*(d["candidates"] for d in reports))),
        cost_cny=f"{sum(Decimal(d['cost_cny']) for d in reports):.8f}",
    )


def compare_examples(examples, main, stress, focus, controls):
    """A separate, freshly paired comparison with the same pre-optimization control."""
    check(examples.get("experiment") == "contracts-examples", "Wrong example cohort")
    usage = audit(examples, controls)
    check(
        examples["tariff"] == main["tariff"]
        and examples["version"] == main["version"]
        and datetime.fromisoformat(examples["started_at"])
        >= max(datetime.fromisoformat(d["finished_at"]) for d in (main, stress, focus)),
        "Incompatible example cohort",
    )
    originals = {
        (r["id"], r["scenario"]): r["calls"][0]["request_sha256"]
        for d in (main, stress)
        for r in d["rows"]
        if r["id"] in EXAMPLE_CASES
    }
    rows = examples["rows"]
    check(FOCUS <= originals.keys() and len(rows) == 2 * len(originals), "Incomplete example cohort")
    for row in rows:
        check(
            row["calls"][0]["request_sha256"] == originals[row["id"], row["scenario"]],
            "Example input changed",
        )

    def group(keys):
        return completion_outcomes([r for r in rows if (r["id"], r["scenario"]) in keys], main["tariff"])

    return dict(
        full=group(originals),
        original_seven=group(FOCUS),
        remaining=group(originals.keys() - FOCUS),
        usage=usage,
    )


def completion_study(main, stress, focus, pilot, examples, controls):
    """Include pilot and interrupted usage in expenses, never in the formal verdicts."""
    result = compare_completion(main, stress, focus, controls)
    check(pilot.get("experiment") == "completion", "Wrong pilot")
    usage = audit(pilot, controls)
    check(
        pilot["tariff"] == main["tariff"]
        and pilot["version"] == main["version"]
        and datetime.fromisoformat(pilot["finished_at"])
        <= min(datetime.fromisoformat(d["started_at"]) for d in (main, stress, focus)),
        "Incompatible pilot",
    )
    start = {(r["id"], r["scenario"]): r["calls"][0]["request_sha256"] for r in main["rows"]}
    for row in pilot["rows"]:
        check(
            row["calls"][0]["request_sha256"] == start[row["id"], row["scenario"]],
            "Pilot input changed",
        )
    result["pilot"] = {**completion_outcomes(pilot["rows"], pilot["tariff"]), "usage": usage}
    result["examples"] = compare_examples(examples, main, stress, focus, controls)
    additional = result["examples"]["usage"]
    calls = [c for d in (pilot, examples) for stop in d.get("network_stops", []) for c in stop["calls"]]
    interrupted = Decimal(result["interrupted_cny"]) + sum(Decimal(c["cost_cny"]) for c in calls)
    cost = Decimal(result["cost_cny"]) + Decimal(usage["cost_cny"]) + Decimal(additional["cost_cny"])
    result["development_total"] = dict(
        calls=result["calls"] + usage["requests"] + additional["requests"],
        interrupted_requests=result["interrupted_requests"] + len(calls),
        interrupted_cny=f"{interrupted:.8f}",
        cost_cny=f"{cost:.8f}",
    )
    return result


def targets_table(study):
    """Summarize the seven previous failures without counting repetitions as new tickets."""
    scenarios = {"regular": "常规", "repeat": "旧线索", "runbook": "连续复查"}
    labels = {"budget": "预算用尽", "hidden": "隐藏未过"}
    lines = [
        "| 缺陷 | 工单 | 上轮原因 | 通过（前 → 后） | 调用（前 → 后） | 费用（元，前 → 后） |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for item in study["targets"]:
        pre, post = item["before"], item["after"]
        lines.append(
            f"| {item['id']} | {scenarios[item['scenario']]} | {labels[item['previous']]} "
            f"| {pre['verified']}/3 → {post['verified']}/3 | {pre['calls']} → {post['calls']} "
            f"| {pre['cost_cny']} → {post['cost_cny']} |"
        )
    return "\n".join(lines)


def paired_table(data):
    """Reproduce the compact per-task Markdown table from a fully audited report."""
    scenarios = {"regular": "常规", "repeat": "旧线索", "runbook": "连续复查"}
    verdicts = {
        "verified": "通过",
        "tests_failed": "未通过",
        "task_failed": "中止",
        "no_patch": "未提交",
        "scope_violation": "越界",
        "insufficient_evidence": "未验证",
    }

    def cell(row):
        repeats = sum(k in ("warning", "pause") for k in shadow(row["trace"]))
        charge = sum(Decimal(c["cost_cny"]) for c in row["calls"])
        label = verdicts[row["outcome"]]
        if experiment == "completion" or experiment.startswith("contracts") or experiment in PRESERVATION:
            if not row["submitted"] and len(row["calls"]) == LIMIT:
                label = "耗尽未交"
            elif row["outcome"] == "tests_failed":
                after = row["verification"]["after"]
                hidden = after["acceptance_passed"] < after["acceptance"]
                public = after["passed"] - after["acceptance_passed"] < 3
                label = "公开和隐藏未过" if public and hidden else "隐藏未过" if hidden else "公开未过"
        return f"{label} · {len(row['calls'])} · {repeats} · {charge:.8f}"

    experiment = data.get("experiment", "main")
    arms = policies(experiment)
    recovery = arms == RECOVERY_ARMS
    header = "| 题目 | 工单 | 优化前 | 优化后 |" if recovery else "| 题目 | 工单 | 关闭纠偏 | 开启纠偏 |"
    lines = [header, "| --- | --- | --- | --- |"]
    size = 2 * len(FOCUS) if experiment == "contracts-focus" else len(data["rows"])
    if experiment in PRESERVATION:
        size //= PRESERVATION[experiment]
    for i in range(0, len(data["rows"]), size):
        rows = {(r["id"], r["scenario"], r["arm"]): r for r in data["rows"][i : i + size]}
        suffix = f" · 第 {2 + i // size} 次" if experiment == "contracts-focus" else ""
        if experiment in PRESERVATION:
            suffix = f" · 第 {1 + i // size} 次"
        for case in CASES:
            for name, label in scenarios.items():
                if (case.id, name, arms[0]) in rows:
                    first, second = (cell(rows[case.id, name, a]) for a in arms)
                    lines.append(f"| {case.id} | {label}{suffix} | {first} | {second} |")
    return "\n".join(lines)


def replay(data, controls):
    """Rebuild one original per case and run each distinct candidate once in Docker."""
    audit(data, controls)
    replayed = {}
    comparisons = 0
    with tempfile.TemporaryDirectory(prefix="cp-paired-replay-") as tmp:
        root = Path(tmp).resolve()
        cli, image = docker_cli(root / "config")
        check(image == controls["image"], "Docker image differs from controls")
        for case in CASES:
            tree = case.tree(include_hidden=True)
            tests = sorted(NAMES)
            before = run_suite(cli, image, root / case.id / "base", tree, tests, ())
            check(counts(before).model_dump() == controls["cases"][case.id]["original"], "Original changed")
            check(before.keys() == inventory(case), "Test names changed")
            for row in data["rows"]:
                if case.id != row["id"] or "patch_sha256" not in row:
                    continue
                key = row["patch_sha256"]
                pair = (case.id, key)
                if pair not in replayed:
                    patch = data["candidates"][key]
                    files = {**tree, **{name: patch[name].encode() for name in case.files if name in patch}}
                    after = run_suite(cli, image, root / case.id / str(len(replayed)), files, tests, ())
                    result = Verification(before=counts(before), after=counts(after))
                    compare(result, before, after)
                    replayed[pair] = result.model_dump()
                result = replayed[pair]
                for field in ("status", "before", "after", "fixed", "regressions", "failures"):
                    check(
                        result[field] == row["verification"][field], f"{case.id}: replay differs on {field}"
                    )
                comparisons += 1
            print(f"{case.id}: {comparisons} proposals checked so far", flush=True)
    return dict(originals=len(CASES), distinct_candidates=len(replayed), comparisons=comparisons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=CURRENT)
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--recovery", action="store_true", help="Audit and combine both recovery studies")
    study.add_argument("--completion", action="store_true", help="Compare all tickets and the seven repeats")
    parser.add_argument("--table", action="store_true", help="Print a paired Markdown table")
    parser.add_argument(
        "--replay", action="store_true", help="Also rerun original and candidate code in Docker"
    )
    args = parser.parse_args()
    controls = json.loads(BASELINE.read_text(encoding="utf8"))
    if args.recovery or args.completion:
        if args.replay or args.report != CURRENT:
            parser.error("Use --report and --replay separately for each study")
        paths = (
            (COMPLETION, COMPLETION_STRESS, COMPLETION_FOCUS, PILOT, COMPLETION_EXAMPLES)
            if args.completion
            else (RECOVERY, RECOVERY_STRESS)
        )
        reports = [json.loads(path.read_text(encoding="utf8")) for path in paths]
        compare_reports = completion_study if args.completion else compare_recovery
        comparison = compare_reports(*reports, controls)
        print(json.dumps(comparison, indent=2))
        if args.table:
            if args.completion:
                print(targets_table(comparison))
            for report in reports:
                print(paired_table(report))
        return
    data = json.loads(args.report.read_text(encoding="utf8"))
    outcome = replay(data, controls) if args.replay else audit(data, controls)
    print(json.dumps(outcome))
    if args.table:
        print(paired_table(data))


if __name__ == "__main__":
    main()

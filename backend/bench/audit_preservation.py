"""Verify one fresh behavior-preservation trial, including independent 14-test Docker replay.

Only --record saves results. No provider, project import or modification of a live report.
"""

import argparse
import json
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from textwrap import dedent

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.audit_multifile import COMPLETION_EXAMPLES, audit  # noqa: E402
from bench.check_interfaces import (  # noqa: E402
    ARCHIVE,
    EXTRA,
    GUARDS,
    PRESERVE,
    PRESERVE_ARCHIVE,
    SUITES,
    expected_names,
)
from bench.check_multifile import BASELINE, IMPL, check, inventory  # noqa: E402
from bench.multifile_cases import CASES, HIDDEN, PUBLIC  # noqa: E402
from bench.multifile_metrics import (  # noqa: E402
    FOCUS,
    LIMIT,
    PRESERVATION,
    PRESERVATION_TICKETS,
    RECOVERY_ARMS,
    REGRESSIONS,
    SCOPE,
    canonical,
)
from codepilot.verification import docker_cli, run_suite  # noqa: E402


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def check_protocol(report, controls):
    """Anchor cohort, public questions and blind tests to the preceding experiment."""
    check(report.get("experiment") in PRESERVATION, "Unexpected preservation experiment")
    usage = audit(report, controls)
    previous, extra, guards = read(COMPLETION_EXAMPLES), read(ARCHIVE), read(PRESERVE_ARCHIVE)
    audit(previous, controls)
    check(
        report["model"] == previous["model"] and report["parameters"] == previous["parameters"],
        "Incompatible model or call budget",
    )
    for archive, tests in ((extra, SUITES), (guards, GUARDS)):
        check(
            archive["image"] == controls["image"] and archive["tests_sha256"] == canonical(tests),
            "Changed test image or suite",
        )
    prior = {(r["id"], r["scenario"]): r for r in previous["rows"] if r["arm"] == "after"}
    check(set(SCOPE) == {k for k in prior if k[0] in GUARDS}, "Changed scope")
    check(
        all(prior[k]["verified"] and not extra["cases"][k[0]][prior[k]["patch_sha256"]] for k in FOCUS),
        "Previous 12-test score differs",
    )
    check(
        {k for k in FOCUS if guards["cases"][k[0]][prior[k]["patch_sha256"]]} == set(REGRESSIONS),
        "Unexpected regression cohort",
    )
    for row in report["rows"]:
        base = prior[row["id"], row["scenario"]]
        check(
            row["calls"][0]["request_sha256"] == base["calls"][0]["request_sha256"],
            "Changed initial request",
        )
    return usage


def expected(case):
    cases = inventory(case)
    cases.update((EXTRA, n) for n in expected_names(case.id))
    cases.update((PRESERVE, n) for n in expected_names(case.id, True))
    check(len(cases) == 14, "Unexpected test count")
    return cases


def cohort(report):
    # Retain non-submissions in all rates. Deduplicate only identical Docker invocations.
    variants = {}
    for row in report["rows"]:
        keys = variants.setdefault(row["id"], set())
        if "patch_sha256" in row:
            keys.add(row["patch_sha256"])
    return variants


def replay(report, controls):
    """Rebuild fresh projects, never execute a proposal on the host."""
    check_protocol(report, controls)
    return replay_validated_cases(report, controls)


def replay_validated_cases(report, controls):
    """Run the 14-test suite after the caller has audited its cohort and candidate hashes."""
    outcomes = {}
    cases = {case.id: case for case in CASES}
    with tempfile.TemporaryDirectory(prefix="cp-preservation-") as tmp:
        root = Path(tmp).resolve()
        cli, image = docker_cli(root / "config")
        check(image == controls["image"], "Image mismatch")
        for name, keys in cohort(report).items():
            case = cases[name]
            outcomes[name] = {}
            for i, key in enumerate([*IMPL, *sorted(keys)]):
                tree = case.tree(key if key in IMPL else "original", include_hidden=True)
                if key in keys:
                    patch = report["candidates"][key]
                    tree.update({p: patch[p].encode() for p in case.files if p in patch})
                tree[EXTRA] = dedent(SUITES[name]).encode()
                tree[PRESERVE] = dedent(GUARDS[name]).encode()
                tests = sorted([PUBLIC, HIDDEN, EXTRA, PRESERVE])
                verdict = run_suite(cli, image, root / name / str(i), tree, tests, ())
                check(
                    verdict.keys() == expected(case) and "skip" not in verdict.values(),
                    "Missing or skipped tests",
                )
                outcomes[name][key] = sorted(
                    f"{path} · {label}" for (path, label), value in verdict.items() if value != "pass"
                )
            print(f"{name}: 3 controls and {len(keys)} distinct candidates", flush=True)
    return dict(
        experiment=report["experiment"],
        tests_sha256=canonical([controls["corpus_sha256"], SUITES, GUARDS]),
        image=image,
        cases=outcomes,
    )


def _first_eight(failures):
    return {s for s in failures if s.partition(" · ")[0] in (PUBLIC, HIDDEN)}


def _failed_in(failures, path):
    return sum(label.startswith(path + " · ") for label in failures)


def validate_replay(report, controls, results):
    """Require the original 8 results, including failure names and repair counts, to agree."""
    check(
        results["experiment"] == report["experiment"]
        and results["tests_sha256"] == canonical([controls["corpus_sha256"], SUITES, GUARDS])
        and results["image"] == controls["image"],
        "Replay protocol changed",
    )
    variants = cohort(report)
    outcomes = results["cases"]
    check(outcomes.keys() == variants.keys(), "Missing case")
    archives = {EXTRA: read(ARCHIVE)["cases"], PRESERVE: read(PRESERVE_ARCHIVE)["cases"]}
    cases = {case.id: case for case in CASES}
    for name, keys in variants.items():
        group = outcomes[name]
        check(group.keys() == keys | set(IMPL), "Missing candidate")
        labels = {f"{p} · {n}" for p, n in expected(cases[name])}
        for key, failed in group.items():
            check(failed == sorted(set(failed)) and set(failed) <= labels, "Invalid failure list")
            # An unchanged control or identical patch bytes must still fail the same extra tests.
            for path, prior in archives.items():
                if key in prior[name]:
                    actual = [s.partition(" · ")[2] for s in failed if s.startswith(path + " · ")]
                    check(actual == prior[name][key], "Previously tested result changed")
        for key in IMPL:
            failed = group[key]
            before = controls["cases"][name][key]
            check(
                len(_first_eight(failed)) == before["failed"]
                and _failed_in(failed, HIDDEN) == 5 - before["acceptance_passed"]
                and _failed_in(failed, PRESERVE) == 0
                and bool(_failed_in(failed, EXTRA)) == (key != "reference"),
                "Control changed",
            )
    for row in report["rows"]:
        if "patch_sha256" not in row:
            continue
        group = outcomes[row["id"]]
        initial = _first_eight(group["original"])
        failed = _first_eight(group[row["patch_sha256"]])
        result = row["verification"]
        after = result.get("after")
        check(
            after
            and not after["skipped"]
            and len(failed) == after["failed"]
            and _failed_in(failed, HIDDEN) == 5 - after["acceptance_passed"]
            and set(result["failures"]) <= failed
            and result["fixed"] == len(initial - failed)
            and result["regressions"] == len(failed - initial)
            and row["verified"] == (not failed),
            "Replayed eight-test result differs",
        )


def score(row, results):
    if "patch_sha256" not in row:
        return None
    return results["cases"][row["id"]][row["patch_sha256"]]


def _measure(rows, results, stops=()):
    # A paid request before a lost connection still belongs to its arm, but not a new task.
    calls = [c for row in [*rows, *stops] for c in row["calls"]]
    cost = sum((Decimal(c["cost_cny"]) for c in calls), Decimal(0))
    outcomes = [score(r, results) for r in rows]
    passed = outcomes.count([])
    return {
        "tasks": len(rows),
        "passed_8": sum(row["verified"] for row in rows),
        "passed_12": sum(
            failures is not None and not _first_eight(failures) and not _failed_in(failures, EXTRA)
            for failures in outcomes
        ),
        "passed_14": passed,
        "no_patch": sum(not r["submitted"] for r in rows),
        "exhausted": sum(not r["submitted"] and len(r["calls"]) == LIMIT for r in rows),
        "regressions": sum(bool(_failed_in(f, PRESERVE)) for f in outcomes if f is not None),
        "guided": sum(any(c["record_hint"] or c["segment_hint"] for c in r["calls"]) for r in rows),
        "header_guided": sum(any(c.get("header_hint") for c in r["calls"]) for r in rows),
        "calls": len(calls),
        "cost_cny": f"{cost:.8f}",
        "per_fixed_cny": f"{cost / passed:.8f}" if passed else None,
        **{k: sum(c[k] for c in calls) for k in ("hit", "miss", "completion")},
    }


def summarize(report, controls, results):
    usage = check_protocol(report, controls)
    validate_replay(report, controls, results)
    rows = report["rows"]
    all_tickets = set(PRESERVATION_TICKETS[report["experiment"]])

    def group(keys):
        chosen = [r for r in rows if (r["id"], r["scenario"]) in keys]
        stops = [s for s in report.get("network_stops", []) if (s["id"], s["scenario"]) in keys]
        stats = {
            arm: _measure(
                [r for r in chosen if r["arm"] == arm], results, [s for s in stops if s["arm"] == arm]
            )
            for arm in RECOVERY_ARMS
        }
        changes = dict(both=0, gained=0, lost=0, neither=0)
        for a, b in zip(chosen[::2], chosen[1::2], strict=True):
            paired = {r["arm"]: score(r, results) == [] for r in (a, b)}
            if paired["before"]:
                changes["both" if paired["after"] else "lost"] += 1
            else:
                changes["gained" if paired["after"] else "neither"] += 1
        return {**stats, "paired": changes}

    totals = {"usage": usage, "all": group(all_tickets), "targets": group(REGRESSIONS)}
    arms = [totals["all"][arm] for arm in RECOVERY_ARMS]
    check(
        sum(a["calls"] for a in arms) == usage["requests"]
        and sum(Decimal(a["cost_cny"]) for a in arms) == Decimal(usage["cost_cny"]),
        "Unallocated usage",
    )
    if report["experiment"] == "preserve-scope":
        totals.update(seven=group(FOCUS), remaining=group(all_tickets - set(REGRESSIONS)))
    elif report["experiment"] == "preserve-final":
        totals["csv"] = group({k for k in all_tickets if k[0] == "csv"})
    totals["tickets"] = {f"{k}/{s}": group({(k, s)}) for k, s in sorted(all_tickets)}
    return totals


def table(totals):
    rows = [
        "| 范围 | 通过原 8 项 | 通过 12 项 | 通过 14 项 | 新增回归 | 调用 | 按量费用（元） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    groups = dict(totals["tickets"])
    if "csv" in totals:
        groups.update({"目标三单": totals["targets"], "三种 CSV": totals["csv"]})
    if "seven" in totals:
        groups.update(
            {"目标三单": totals["targets"], "上轮七单": totals["seven"], "目标以外六单": totals["remaining"]}
        )
    groups["合计"] = totals["all"]
    for title, group in groups.items():
        fields = ("passed_8", "passed_12", "passed_14", "regressions", "calls", "cost_cny")
        arms = [group[k] for k in RECOVERY_ARMS]
        cells = [
            " → ".join(str(a[f]) + (f"/{a['tasks']}" if f.startswith("passed_") else "") for a in arms)
            for f in fields
        ]
        rows.append("| " + " | ".join([title, *cells]) + " |")
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--checks", required=True, type=Path, help="Recorded 14-test results")
    parser.add_argument("--replay", action="store_true", help="Replay in offline Docker and compare")
    parser.add_argument(
        "--record", action="store_true", help="Save a new replay, never replace prior evidence"
    )
    parser.add_argument("--table", action="store_true")
    args = parser.parse_args()
    if args.record and (not args.replay or args.checks.exists()):
        parser.error("--record requires --replay and a new checks file")
    report, controls = read(args.report), read(BASELINE)
    results = replay(report, controls) if args.replay else read(args.checks)
    totals = summarize(report, controls, results)
    if args.record:
        with args.checks.open("x", encoding="utf8") as file:
            print(json.dumps(results, ensure_ascii=False, indent=2), file=file)
    elif args.replay:
        check(results == read(args.checks), "14-test replay differs from archive")
    print(table(totals) if args.table else json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()

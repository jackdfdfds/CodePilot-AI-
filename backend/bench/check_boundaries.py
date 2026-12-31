"""Replay public Python snapshots and archived edits without generating new proposals."""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import oss_reverse, oss_suite, oss_transfer  # noqa: E402
from bench.oss_results import decode  # noqa: E402
from bench.oss_suite import require, tree_id  # noqa: E402
from codepilot.iterator_checks import SLICE_CHECK, WINDOW_CHECK  # noqa: E402
from codepilot.local_checks import _functions, local_checks  # noqa: E402
from codepilot.numeric_checks import NUMERIC_CHECK  # noqa: E402
from codepilot.signatures import signature_changed  # noqa: E402

# Fixed, bounded source views. These probes compare the same location on both
# controls, independently of what files a future model might choose to read.
VIEWS = {
    "M2": ("more_itertools/more.py", 3440, 3559, "replace", WINDOW_CHECK),
    "M3": ("more_itertools/more.py", 322, 480, "_get_slice", SLICE_CHECK),
    "H5": ("src/humanize/time.py", 90, 171, "naturaldelta", NUMERIC_CHECK),
}


def advised(label, files):
    path, start, end, target, note = VIEWS[label]
    lines = files[path].decode("utf-8-sig").splitlines()[start - 1 : end]
    functions = {fn.name for _, fn in _functions("\n".join(lines))}
    require(target in functions, f"Missing function in {label} control window")
    read = dict(
        status="done",
        file=path,
        start_line=start,
        end_line=start + len(lines) - 1,
        result="\n".join(f"L{i}|{line}" for i, line in enumerate(lines, start)),
    )
    messages = [
        dict(role="system"),
        dict(role="user", content=oss_transfer.goal(label)),
        dict(role="tool", content=json.dumps(read)),
    ]
    project = SimpleNamespace(seen={path: set(range(start, start + len(lines)))}, excluded=set())
    return note in local_checks(messages, project)


def probe(work, label, base, variants):
    """Run just the supplemental suite, always with the same positive and negative controls."""
    from bench.check_local_cases import NONFINITE
    from bench.iterator_probes import SUITES

    source = NONFINITE if label == "H5" else SUITES[label]
    path = "tests/test_boundary_probe.py"
    require(path not in base, "Refusing to replace a test")
    args = list(oss_suite.PYTEST)
    args[args.index("tests")] = path
    results = {}
    with patch.object(oss_suite, "PYTEST", args):
        for name, edits in variants.items():
            results[name] = oss_suite.grade(work, base | edits | {path: source.encode()})
    check_results(results)
    return results


def check_results(results):
    expect = {"base", "official"} | {
        f"{order}-{arm}" for order in ("first", "reverse") for arm in oss_transfer.ARMS
    }
    require(set(results) == expect, "Incomplete comparison")
    green = results["official"]
    require(oss_suite.passed(green, green), "Official control failed")
    require(results["base"]["failed"] > 0, "Defect not reproduced")
    for name, result in results.items():
        require(
            result["suite"] == green["suite"]
            and result["total"] == green["total"]
            and result["failed"] == len(set(result["failures"])) <= result["total"]
            and not result["skipped"]
            and not result["errors"]
            and result["rc"] == int(bool(result["failed"])),
            f"Invalid supplemental results for {name}",
        )


def audit(work, *, docker=False):
    primary, reverse = (oss_transfer.read(p) for p in (oss_transfer.ARCHIVE, oss_reverse.ARCHIVE))
    oss_reverse.paired(primary, reverse)
    result = dict(checked=0, signature_changes=[], windows={})
    if docker:
        result["probes"] = {}
    for label in oss_transfer.TASKS:
        case = oss_transfer.CASES[label]
        control = primary["controls"][label]
        with oss_transfer.environment(arrow=case["project"] == "arrow"):
            base, _, official = oss_suite.fixtures(work, case)
            require(
                tree_id(base) == control["snapshot"] and tree_id(official) == control["official"],
                f"Control mismatch for {label}",
            )
            variants = {"base": {}, "official": official}
            for order, data in (("first", primary), ("reverse", reverse)):
                for row in data["rows"]:
                    if row["id"] != label:
                        continue
                    edits = decode(case, base, row["patch"])
                    require(tree_id(edits) == row["candidate_sha256"], "Candidate mismatch")
                    name = order + "-" + row["arm"]
                    variants[name] = edits
                    result["checked"] += 1
                    for path, content in edits.items():
                        if signature_changed(base[path].decode(), content.decode()):
                            result["signature_changes"].append([label, name, path])
            if label in VIEWS:
                hit, fixed = advised(label, base), advised(label, base | official)
                require(hit and not fixed, f"Unexpected advice for {label}")
                result["windows"][label] = {"base": hit, "official": fixed}
                if docker:
                    result["probes"][label] = probe(work, label, base, variants)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="Prepared oss_transfer directory with source/ and wheels/")
    parser.add_argument("--docker", action="store_true", help="Also run independent tests without networking")
    parser.add_argument(
        "--check", action="store_true", help="Compare the selected checks to the saved report"
    )
    args = parser.parse_args()
    report = audit(args.work.resolve(), docker=args.docker)
    if args.check:
        expected = oss_transfer.read(oss_suite.ROOT / "docs/v5-boundary-probes.json")
        if not args.docker:
            del expected["probes"]
        require(report == expected, "Replay differs from archived checks")
        print("Replay matched the saved report.")
    else:
        print(json.dumps(report, indent=2))

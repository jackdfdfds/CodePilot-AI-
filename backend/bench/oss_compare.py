"""Show both the registered submission metric and the end-of-budget workspace check."""

import argparse
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.oss_results import ARMS, audit
from bench.oss_suite import CASES, ROOT, passed


def compared(data):
    audit(data)
    pairs = {label: {} for label in CASES}
    for row in data["rows"]:
        label, arm = row["id"], row["arm"]
        tests = row["score"]
        fixed = bool(tests and not row["out_of_scope"] and passed(tests, data["controls"][label]["fixed"]))
        pairs[label][arm] = {
            "submitted_and_verified": row["outcome"] == "verified",
            "workspace_verified": fixed,
            "has_edit": bool(row["patch"]),
            "status": row["exit"],
            "calls": len(row["calls"]),
            "cost": sum(Decimal(c["cost_cny"]) for c in row["calls"]),
        }
    return pairs


def matrix(pairs, field):
    return Counter(tuple(pair[arm][field] for arm in ARMS) for pair in pairs.values())


def show(data):
    pairs = compared(data)
    print("Task | mini-SWE-agent (submitted and passed / passing edit / calls / CNY) | CodePilot")
    for label, pair in pairs.items():
        values = []
        for arm in ARMS:
            row = pair[arm]
            values.append(
                f"{int(row['submitted_and_verified'])} / {int(row['workspace_verified'])} / "
                f"{row['calls']} / {row['cost']:.8f}"
            )
        print(label, *values, sep=" | ")
    for field in ("submitted_and_verified", "workspace_verified"):
        counts = matrix(pairs, field)
        print(
            field,
            "both",
            counts[True, True],
            "mini only",
            counts[True, False],
            "CodePilot only",
            counts[False, True],
            "neither",
            counts[False, False],
        )
    for arm in ARMS:
        print(arm, data["summary"][arm])
    if "settlement" in data:
        print("Account", data["settlement"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", nargs="?", type=Path, default=ROOT / "docs/v5-oss.json")
    show(json.loads(cli.parse_args().report.read_text("utf8")))

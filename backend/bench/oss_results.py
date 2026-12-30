"""Portable evidence, deterministic scoring and replay of the OSS pairs."""

import argparse
import difflib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.deepseek_usage import MODEL, PRICE_URL, RATES, SCALE, money  # noqa: E402
from bench.oss_suite import (  # noqa: E402
    CASES,
    HERE,
    SPEC,
    allowed,
    digest,
    fixtures,
    grade,
    passed,
    require,
    tree_id,
    write_json,
)

ARMS = ("mini", "codepilot")
LIMIT = 8
CST = timezone(timedelta(hours=8))


def schedule():
    for i, label in enumerate(SPEC["order"]):
        for arm in ARMS[:: (-1 if i % 2 else 1)]:
            yield label, arm


def tariff(at, holiday=False):
    dt = at.astimezone(CST)
    peak = not holiday and dt.weekday() < 5 and (9 <= dt.hour < 12 or 14 <= dt.hour < 18)
    return "peak" if peak else "offpeak"


def fee(call, rate):
    hit, miss, output = RATES[rate]
    return call["hit"] * hit + call["miss"] * miss + call["completion"] * output


def goal(label):
    return SPEC["template"] + CASES[label]["issue"]


def protocol(controls, holiday, budget):
    require(set(controls) == set(CASES), "Incomplete controls")
    for label, c in controls.items():
        a, b, z = c["public"], c["before"], c["fixed"]
        require(
            c["id"] == label and passed(a, a) and passed(z, z) and b["total"] > a["total"],
            "Invalid original or reference test run",
        )
        require(
            b["rc"] == 1
            and b["failed"] > 0
            and not b["errors"]
            and b["total"] == z["total"]
            and b["suite"] == z["suite"]
            and b["skip_id"] == z["skip_id"],
            "Unproven failure",
        )
    files = (
        "oss_cases.json",
        "oss_suite.py",
        "oss_mini.py",
        "oss_live.py",
        "oss_results.py",
        "deepseek_usage.py",
        "live_repairs.py",
    )
    return dict(
        version=1,
        codepilot=SPEC["codepilot"],
        mini=SPEC["mini"],
        image=SPEC["image"],
        sources={p: digest((HERE / p).read_bytes().replace(b"\r\n", b"\n")) for p in files},
        task_sha256={label: digest(goal(label).encode()) for label in CASES},
        controls_sha256=digest(controls),
        order=[list(pair) for pair in schedule()],
        model=MODEL,
        max_calls=LIMIT,
        temperature=0,
        thinking="disabled",
        max_tokens=3072,
        holiday=holiday,
        ceiling_each=str(budget),
        price_url=PRICE_URL,
        rates={name: list(items) for name, items in RATES.items()},
    )


def encode(base, edits):
    """Store only inserted text and original line intervals, zero-based and end-exclusive."""
    out = {}
    for name, raw in edits.items():
        before, after = [data.decode().splitlines(True) for data in (base[name], raw)]
        matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
        out[name] = [
            [i, j, "".join(after[k:end])] for op, i, j, k, end in matcher.get_opcodes() if op != "equal"
        ]
    return out


def decode(case, base, patch):
    result = {}
    for name, operations in patch.items():
        require(allowed(case, base, name) and operations, "Not package source")
        lines = base[name].decode().splitlines(True)
        current, output = 0, []
        for start, end, text in operations:
            require(
                type(start) is int
                and type(end) is int
                and current <= start <= end <= len(lines)
                and isinstance(text, str)
                and "\x00" not in text,
                "Bad line edit",
            )
            output.extend(lines[current:start])
            output.append(text)
            current = end
        output.extend(lines[current:])
        result[name] = "".join(output).encode()
        require(result[name] != base[name] and len(result[name]) <= 524288, "Invalid changed file")
    return result


def outcome(row, reference):
    if row["out_of_scope"]:
        return "scope"
    submitted = row["exit"] == {"mini": "Submitted", "codepilot": "Proposed"}[row["arm"]]
    if not submitted:
        return "limit" if len(row["calls"]) == LIMIT else "no_submission"
    if not row["patch"]:
        return "no_change"
    return "verified" if passed(row["score"], reference) else "tests_failed"


def summarize(rows):
    summary = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        calls = [c for r in group for c in r["calls"]]
        wins = sum(r["outcome"] == "verified" for r in group)
        total = sum(fee(c, c["tariff"]) for c in calls)
        summary[arm] = dict(
            tasks=len(group),
            verified=wins,
            calls=len(calls),
            submitted=sum(r["exit"] in ("Submitted", "Proposed") for r in group),
            cost_cny=money(total),
            offpeak_equivalent_cny=money(sum(fee(c, "offpeak") for c in calls)),
            cost_per_fix_cny=round(total / SCALE / wins, 8) if wins else None,
            **{k: sum(c[k] for c in calls) for k in ("hit", "miss", "prompt", "completion")},
        )
    return summary


def audit(data, *, scored=True):
    cfg = data["protocol"]
    require(
        cfg == protocol(data["controls"], cfg["holiday"], cfg["ceiling_each"])
        and digest(cfg) == data["protocol_sha256"],
        "Changed lock or source",
    )
    require(len(set(SPEC["order"])) == len(CASES) == 10 and len(SPEC["repos"]) == 3, "Wrong cases")
    require(Decimal(0) < Decimal(cfg["ceiling_each"]) <= 1, "Invalid budget")
    rows = data["rows"]
    require([(r["id"], r["arm"]) for r in rows] == list(schedule()), "Incomplete or reordered")
    models, spend = set(), dict.fromkeys(ARMS, 0)
    for row in rows:
        label, arm = row["id"], row["arm"]
        require(0 < len(row["calls"]) <= LIMIT, "Missing or excess calls")
        require(row["snapshot"] == data["controls"][label]["snapshot"], "Different snapshot")
        require(row["task_sha256"] == cfg["task_sha256"][label], "Different goal")
        require(row["patch_sha256"] == digest(row["patch"]), "Changed patch")
        for c in row["calls"]:
            models.add(c["model"])
            require(
                all(type(c[k]) is int and c[k] >= 0 for k in ("hit", "miss", "prompt", "completion")),
                "Bad tokens",
            )
            require(
                c["prompt"] == c["hit"] + c["miss"] and c["completion"] <= c["max_tokens"] <= 3072,
                "Mismatched usage",
            )
            require(re.fullmatch("[a-f0-9]{64}", c["request_sha256"]), "Missing request hash")
            require(c["tariff"] == tariff(datetime.fromisoformat(c["at"]), cfg["holiday"]), "Wrong tariff")
            amount = fee(c, c["tariff"])
            spend[arm] += amount
            require(c["cost_cny"] == money(amount), "Wrong cost")
        if scored:
            require(bool(row["score"]) == bool(row["patch"]), "Missing test evidence")
            require(row["outcome"] == outcome(row, data["controls"][label]["fixed"]), "Wrong verdict")
    require(
        len(models) == 1 and re.fullmatch("deepseek-[a-z0-9.-]*flash[a-z0-9.-]*", next(iter(models))),
        "Different response models",
    )
    require(max(spend.values()) <= Decimal(cfg["ceiling_each"]) * SCALE, "Over budget")
    if scored:
        require(data["summary"] == summarize(rows), "Incorrect summary")
    if "settlement" in data:
        settlement = data["settlement"]
        require(settlement["usage_cny"] == money(sum(spend.values())), "Unreconciled usage")
        delta = Decimal(settlement["balance_delta_cny"]) - Decimal(settlement["usage_cny"])
        require(settlement["within_one_fen"] == (abs(delta) <= Decimal("0.01")), "Incorrect settlement flag")


def verify_tree(work, case, control):
    base, hidden, official = fixtures(work, case)
    require(
        tree_id(base) == control["snapshot"]
        and tree_id(hidden) == control["hidden"]
        and tree_id(official) == control["official"],
        "Different fixture",
    )
    return base, hidden


def replay(work, data, jobs=2, *, check=False):
    audit(data, scored=check)
    require(1 <= jobs <= 4, "Choose 1-4 jobs")

    def run(row):
        label = row["id"]
        case = CASES[label]
        control = data["controls"][label]
        base, hidden = verify_tree(work, case, control)
        edits = decode(case, base, row["patch"])
        require(tree_id(edits) == row["candidate_sha256"], "Patch did not reconstruct")
        score = None
        if edits:
            name = label + "-" + row["arm"]
            score = grade(work, base | hidden | edits, debug=work / (name + ".log"))
            write_json(work / (name + "-score.json"), score)
        if check:
            require(row["score"] == score, "Reproduction mismatch " + label)
        row["score"] = score
        row["outcome"] = outcome(row, control["fixed"])
        print(label, row["arm"], row["outcome"], len(row["calls"]), flush=True)

    with ThreadPoolExecutor(jobs) as pool:
        list(pool.map(run, data["rows"]))
    data["summary"] = summarize(data["rows"])
    audit(data)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["score", "audit", "replay"])
    cli.add_argument("report", type=Path)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--jobs", type=int, default=2)
    args = cli.parse_args()
    data = json.loads(args.report.read_text("utf8"))
    if args.action == "audit":
        audit(data)
    else:
        require(args.work, "Pass --work with the Git objects and wheels")
        replay(args.work.resolve(), data, args.jobs, check=args.action == "replay")
        if args.action == "score":
            write_json(args.work / "scored.json", data)
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    main()

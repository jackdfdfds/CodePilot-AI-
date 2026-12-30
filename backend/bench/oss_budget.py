"""Prepare a 12-call copy and compare its historical OSS trials with the frozen 8-call run."""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.deepseek_usage import money  # noqa: E402
from bench.oss_results import ARMS, audit, fee, goal, outcome, protocol, schedule, summarize, tariff  # noqa: E402
from bench.oss_suite import CASES, HERE, ROOT, digest, git, passed, require  # noqa: E402

BENCH_REV = "1825b2d687013f51af30fb1f11615b377b83becb"
EIGHT = ROOT / "docs/v5-oss.json"
TWELVE = ROOT / "docs/v5-oss-12.json"
ORIGINAL = "48f6a4f6346da84a2673dbd683bc13f92af26d5fee4950469571094543e837e6"
PUBLISHED = "35c0246e4f22b589512b2d94e11ccad80b28066b27ece2a8003e9dc952e1b2ef"
CUE = "最多 8 次模型请求，包含最终提交。"
# These are the only four substitutions allowed in the separate checkout.
CHANGES = {
    "oss_cases.json": (CUE, CUE.replace(" 8 ", " 12 ")),
    "oss_results.py": ("\nLIMIT = 8\n", "\nLIMIT = 12\n"),
    "oss_mini.py": ("step_limit=8, cost_limit=0", "step_limit=12, cost_limit=0"),
    "oss_live.py": ("max_requests=80, send=self.forward", "max_requests=120, send=self.forward"),
}


def original():
    raw = EIGHT.read_bytes().replace(b"\r\n", b"\n")
    require(digest(raw) == ORIGINAL, "Wrong 8-call archive")
    data = json.loads(raw)
    audit(data)
    return data


def read_run(path=TWELVE):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if path.resolve() == TWELVE.resolve():
        require(digest(raw) == PUBLISHED, "Wrong 12-call archive")
    return json.loads(raw)


def variants():
    texts = {}
    for name, (before, after) in CHANGES.items():
        text = (HERE / name).read_text("utf8")
        require(text.count(before) == 1, "Missing unique budget setting in " + name)
        texts[name] = text.replace(before, after).encode()
    return texts


def expected(previous):
    old = previous["protocol"]
    cfg = protocol(previous["controls"], old["holiday"], old["ceiling_each"])
    cfg["sources"].update({name: digest(data) for name, data in variants().items()})
    cfg["max_calls"] = 12
    for label in CASES:
        text = goal(label)
        require(text.count(CUE) == 1, "Missing budget cue")
        cfg["task_sha256"][label] = digest(text.replace(*CHANGES["oss_cases.json"]).encode())
    return cfg


def check_lock(data, previous):
    config = expected(previous)
    require(data["controls"] == previous["controls"], "Changed snapshots, test suites or reference results")
    require(data["protocol"] == config, "Not the planned 12-call comparison")
    require(data["protocol_sha256"] == digest(config), "Wrong lock digest")


def prepare(checkout):
    """Use a fresh, independent clone. Never write into the project or through a link."""
    checkout = checkout.resolve()
    require(checkout != ROOT and (checkout / ".git").is_dir(), "Expected a separate clone")
    require(git(checkout, "rev-parse", "HEAD").decode().strip() == BENCH_REV, "Wrong benchmark commit")
    require(not git(checkout, "status", "--porcelain"), "Need a clean clone")
    previous = original()
    bench = checkout / "backend/bench"
    for name, sha in previous["protocol"]["sources"].items():
        path = bench / name
        require(path.resolve() == path and path.stat().st_nlink == 1, "Not a plain separate file")
        require(digest(path.read_bytes().replace(b"\r\n", b"\n")) == sha, "Unexpected input " + name)
    for name, data in variants().items():
        (bench / name).write_bytes(data)
    diff = git(checkout, "diff", "--name-only").decode().splitlines()
    require(set(diff) == {"backend/bench/" + name for name in CHANGES}, "Unexpected files changed")
    print("Expected protocol SHA-256", digest(expected(previous)))


def validate_run(run, previous):
    """Independently check the new records without reconfiguring the original auditor."""
    check_lock(run, previous)
    rows, cfg = run["rows"], run["protocol"]
    require([(r["id"], r["arm"]) for r in rows] == list(schedule()), "Incomplete or reordered")
    require(
        datetime.fromisoformat(run["started_at"]) > datetime.fromisoformat(previous["finished_at"]),
        "Need a fresh experiment",
    )
    start = datetime.fromisoformat(run["started_at"])
    end = datetime.fromisoformat(run["finished_at"])
    require(datetime.fromisoformat(run["locked_at"]) <= start <= end, "Invalid trial interval")
    first_requests = {(r["arm"], r["id"]): r["calls"][0]["request_sha256"] for r in previous["rows"]}
    for row in rows:
        label = row["id"]
        control = run["controls"][label]
        calls = row["calls"]
        require(0 < len(calls) <= 12, "Invalid call count")
        require(
            calls[0]["request_sha256"] != first_requests[row["arm"], label],
            "Reused 8-call initial request",
        )
        require(
            row["snapshot"] == control["snapshot"] and row["task_sha256"] == cfg["task_sha256"][label],
            "Changed case or prompt",
        )
        require(row["patch_sha256"] == digest(row["patch"]), "Changed patch")
        require(
            bool(row["score"]) == bool(row["patch"]) == (row["candidate_sha256"] != digest({})),
            "Missing candidate or tests",
        )
        require(type(row["out_of_scope"]) is int and row["out_of_scope"] >= 0, "Bad file scope")
        # The 8-call outcome helper embeds the old limit; use the new limit only for non-submissions.
        status = {"mini": "Submitted", "codepilot": "Proposed"}[row["arm"]]
        if row["out_of_scope"] or row["exit"] == status:
            verdict = outcome(row, control["fixed"])
        else:
            verdict = "limit" if len(calls) == 12 else "no_submission"
        require(row["outcome"] == verdict, "Wrong verdict")
        for call in calls:
            t = datetime.fromisoformat(call["at"])
            require(start - timedelta(seconds=30) <= t <= end + timedelta(seconds=30), "Wrong response time")
            require(
                call["model"] == cfg["model"] and call["tariff"] == tariff(t, cfg["holiday"]),
                "Model or tariff mismatch",
            )
            require(re.fullmatch("[a-f0-9]{64}", call["request_sha256"]), "Missing request digest")
            require(
                all(type(call[k]) is int and call[k] >= 0 for k in ("hit", "miss", "prompt", "completion"))
                and call["prompt"] == call["hit"] + call["miss"] > 0
                and call["max_tokens"] in (480, cfg["max_tokens"])
                and call["completion"] <= call["max_tokens"],
                "Bad token count",
            )
            require(call["cost_cny"] == money(fee(call, call["tariff"])), "Incorrect call cost")
    summary = summarize(rows)
    require(run["summary"] == summary, "Incorrect rollup")
    totals = [Decimal(summary[a]["cost_cny"]) for a in ARMS]
    require(max(totals) <= Decimal(cfg["ceiling_each"]), "Exceeded budget")
    if "settlement" in run:
        bill = run["settlement"]
        require(Decimal(bill["usage_cny"]) == sum(totals), "Settlement mismatch")
        diff = abs(Decimal(bill["balance_delta_cny"]) - sum(totals))
        require(bill["within_one_fen"] == (diff <= Decimal("0.01")), "Incorrect balance check")


def breakdown(data, arm):
    """Keep every failed task in denominators. Cost comes from all calls, including failures."""
    cases = {}
    for row in data["rows"]:
        if row["arm"] != arm:
            continue
        label = row["id"]
        score = row["score"]
        calls = row["calls"]
        reference = data["controls"][label]["fixed"]
        cases[label] = dict(
            submitted=row["exit"] == ("Submitted" if arm == "mini" else "Proposed"),
            delivered=row["outcome"] == "verified",
            passing=bool(score and not row["out_of_scope"] and passed(score, reference)),
            edited=bool(row["patch"]),
            limit=row["outcome"] == "limit",
            calls=len(calls),
            cost=sum(Decimal(c["cost_cny"]) for c in calls),
            extra_calls=len(calls[8:]),
            extra_cost=sum((Decimal(c["cost_cny"]) for c in calls[8:]), Decimal(0)),
        )
    return cases


def totals(cases):
    fields = (
        "submitted",
        "delivered",
        "passing",
        "edited",
        "limit",
        "calls",
        "cost",
        "extra_calls",
        "extra_cost",
    )
    result = {k: sum(c[k] for c in cases.values()) for k in fields}
    result["over_eight"] = [label for label, c in cases.items() if c["extra_calls"]]
    result["avg_calls"] = result["calls"] / len(cases)
    for k in ("delivered", "passing"):
        result["cost_per_" + k] = round(result["cost"] / result[k], 8) if result[k] else None
    return result


def transitions(a, b, key):
    return {
        "gained": [label for label in CASES if not a[label][key] and b[label][key]],
        "lost": [label for label in CASES if a[label][key] and not b[label][key]],
    }


def token_costs(data, arm):
    """Separate the effect of cached input, uncached input and generated output."""
    calls = [c for row in data["rows"] if row["arm"] == arm for c in row["calls"]]
    categories = ("hit", "miss", "completion")
    result = {}
    for key in categories:
        cost = sum(fee({k: c[k] if k == key else 0 for k in categories}, c["tariff"]) for c in calls)
        result[key] = {"tokens": sum(c[key] for c in calls), "cost_cny": money(cost)}
    return result


def comparison(previous, run):
    audit(previous)
    validate_run(run, previous)
    result = {}
    for arm in ARMS:
        before, after = (breakdown(data, arm) for data in (previous, run))
        a, b = totals(before), totals(after)
        delivered = transitions(before, after, "delivered")
        result[arm] = {
            "eight": a,
            "twelve": b,
            "change_calls": b["calls"] - a["calls"],
            "change_cost": b["cost"] - a["cost"],
            "change_first_eight_cost": b["cost"] - b["extra_cost"] - a["cost"],
            "tokens_eight": token_costs(previous, arm),
            "tokens_twelve": token_costs(run, arm),
            "delivered": delivered,
            "delivery_gain_already_passed": [k for k in delivered["gained"] if before[k]["passing"]],
            "delivery_gain_new_pass": [k for k in delivered["gained"] if not before[k]["passing"]],
            "passing": transitions(before, after, "passing"),
            "delivered_after_eight": [k for k in CASES if after[k]["delivered"] and after[k]["calls"] > 8],
        }
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("prepare").add_argument("checkout", type=Path)
    commands.add_parser("lock-check").add_argument("lock", type=Path)
    commands.add_parser("compare").add_argument("report", type=Path, nargs="?", default=TWELVE)
    args = cli.parse_args()
    if args.action == "prepare":
        prepare(args.checkout)
    elif args.action == "lock-check":
        data = json.loads(args.lock.read_text("utf8"))
        check_lock(data, original())
        print("Verified", data["protocol_sha256"])
    else:
        run = read_run(args.report)
        print(json.dumps(comparison(original(), run), indent=2, default=str))


if __name__ == "__main__":
    main()

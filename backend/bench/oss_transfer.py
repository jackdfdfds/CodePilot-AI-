"""Frozen eight-call CodePilot comparison: the original ten tasks and six transfer tasks."""

import argparse
import io
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import oss_suite as b  # noqa: E402
from bench.oss_suite import HERE, ROOT, digest, require, tree_id, write_json  # noqa: E402

# Workers import only the standard library and the fixture code until they load
# codepilot from the selected Git export, not the worktree.
EXTRA = json.loads((HERE / "oss_transfer.json").read_text("utf8"))
REVISIONS = {"before": EXTRA["baseline"], "after": "3d0d4881a0119ae4bd325297f028ce22a825e7c2"}
ARMS = tuple(REVISIONS)
CASES = {**b.CASES, **{c["id"]: c for c in EXTRA["new_cases"]}}
GROUPS = {"original": b.SPEC["order"], "transfer": EXTRA["new_order"]}
TASKS = GROUPS["original"] + GROUPS["transfer"]
LIMIT = 8
CHECKS = ("calendar", "zone", "fallback", "flow")
ARCHIVE = ROOT / "docs/v5-local-checks.json"
_PIN = "1e4803bf391c9c6860eff4bdaf42f90ee411d0ad"
_NEW_LINKS = {CASES[k][rev] for k in ("S5", "S6") for rev in ("base", "fix")}
_METADATA = {CASES["H4"][rev] for rev in ("base", "fix")}


def read(path):
    return json.loads(path.read_text("utf8"))


def schedule():
    for i, label in enumerate(TASKS):
        for arm in ARMS if i % 2 == 0 else reversed(ARMS):
            yield label, arm


def goal(label):
    return b.SPEC["template"] + CASES[label]["issue"]


def extended_tree(source, ref):
    """Recent semver snapshots add a fourth link to a tracked example. No link is created."""
    entries, links = {}, {}
    for record in b.git(source, "ls-tree", "-r", "-z", "-l", ref).split(b"\0")[:-1]:
        meta, path = record.split(b"\t", 1)
        mode, kind, oid, length = meta.split()
        name = path.decode()
        require(kind == b"blob" and b.safe(name), "Bad tree")
        if mode == b"120000":
            require(
                name
                in (
                    "tests/get_version.py",
                    "tests/coerce.py",
                    "tests/convert2semver.py",
                    "tests/semverwithvprefix.py",
                ),
                "Unexpected alias",
            )
            links[name] = "docs/advanced/" + Path(name).name
        else:
            require(mode in (b"100644", b"100755"), "Bad file type")
        entries[name] = (oid, int(length))
    require(len({n.casefold() for n in entries}) == len(entries) <= 500, "Bad path count")
    require(sum(n for _, n in entries.values()) <= 8 * 1024**2, "Large tree")
    data = b.git(source, "cat-file", "--batch", data=b"".join(oid + b"\n" for oid, n in entries.values()))
    stream = io.BytesIO(data)
    files = {}
    for name, (oid, length) in entries.items():
        require(stream.readline().split() == [oid, b"blob", str(length).encode()], "Blob mismatch")
        files[name] = stream.read(length)
        require(stream.read(1) == b"\n", "Truncated blob")
    for link, target in links.items():
        require(files[link] == ("../" + target).encode(), "Redirected example")
        files[link] = files[target]
    require(sum(map(len, files.values())) <= 8 * 1024**2, "Large tree")
    return files


@contextmanager
def environment(*, arrow=False):
    """Temporarily configure the frozen suite in a dedicated CLI process.

    All threads within a batch use one environment. Never add the Arrow
    plugin or dependencies to the original ten tasks.
    """
    spec = dict(b.SPEC, repos=b.SPEC["repos"] | EXTRA["new_repos"])
    pytest = list(b.PYTEST)
    if arrow:
        spec["wheels"] = b.SPEC["wheels"] | EXTRA["arrow_wheels"]
        pytest.extend(["-p", "pytest_mock.plugin"])
    original_snapshot = b.snapshot

    def snapshot(source, ref):
        if ref in _NEW_LINKS:
            return extended_tree(source, ref)
        tree = original_snapshot(source, ref)
        if ref in _METADATA:
            # This release reads package metadata even for an editable install.
            path = "src/humanize-0+snapshot.dist-info/METADATA"
            require(path not in tree, "Unexpected package metadata")
            tree[path] = b"Metadata-Version: 2.1\nName: humanize\nVersion: 0+snapshot\n"
        return tree

    b.dependencies.cache_clear()
    try:
        with (
            patch.object(b, "SPEC", spec),
            patch.object(b, "snapshot", snapshot),
            patch.object(b, "PYTEST", pytest),
        ):
            yield
    finally:
        b.dependencies.cache_clear()


def batches(items, function, jobs):
    require(1 <= jobs <= 4, "Expected 1 to 4 jobs")
    for arrow in (False, True):
        group = [item for item in items if (CASES[item["id"]]["project"] == "arrow") == arrow]
        if group:
            with environment(arrow=arrow), ThreadPoolExecutor(jobs) as pool:
                list(pool.map(function, group))


def config(controls, *, holiday=False):
    from bench.deepseek_usage import MODEL, PRICE_URL, RATES

    require(set(controls) == set(CASES) == set(TASKS) and len(TASKS) == 16, "Missing tasks")
    frozen = read(ROOT / "docs/v5-oss.json")
    require(
        digest((ROOT / "docs/v5-oss.json").read_bytes().replace(b"\r\n", b"\n"))
        == "48f6a4f6346da84a2673dbd683bc13f92af26d5fee4950469571094543e837e6",
        "Original ledger changed",
    )
    for label in TASKS:
        r = controls[label]
        old, red, green = (r[k] for k in ("public", "before", "fixed"))
        require(
            r["id"] == label and b.passed(old, old) and b.passed(green, green), "Invalid positive control"
        )
        require(
            red["rc"] == 1
            and red["failed"]
            and not red["errors"]
            and red["total"] > old["total"]
            and all(red[k] == green[k] for k in ("total", "suite", "skip_id")),
            "Invalid negative control",
        )
        if label in b.CASES:
            require(
                r == frozen["controls"][label]
                and digest(goal(label).encode()) == frozen["protocol"]["task_sha256"][label],
                "Changed original task",
            )
    sources = (
        "oss_cases.json",
        "oss_suite.py",
        "oss_results.py",
        "oss_live.py",
        "live_repairs.py",
        "deepseek_usage.py",
        "oss_transfer.json",
        "oss_transfer.py",
        "oss_transfer_live.py",
    )
    return dict(
        revisions=REVISIONS,
        selection_revision=_PIN,
        groups=GROUPS,
        targets=EXTRA["authoring_targets"],
        order=[list(p) for p in schedule()],
        image=b.SPEC["image"],
        model=MODEL,
        temperature=0,
        thinking="disabled",
        max_calls=LIMIT,
        max_tokens=3072,
        ceiling_each="1",
        holiday=holiday,
        price_url=PRICE_URL,
        rates={k: list(v) for k, v in RATES.items()},
        controls_sha256=digest(controls),
        task_sha256={k: digest(goal(k).encode()) for k in TASKS},
        sources={f: digest((HERE / f).read_bytes().replace(b"\r\n", b"\n")) for f in sources},
    )


def check_lock(data):
    cfg = data["protocol"]
    require(
        cfg == config(data["controls"], holiday=cfg["holiday"]) and data["protocol_sha256"] == digest(cfg),
        "Invalid comparison lock",
    )


def total(rows):
    calls = [c for row in rows for c in row["calls"]]
    cost = sum((Decimal(c["cost_cny"]) for c in calls), Decimal(0))
    wins = sum(row["outcome"] == "verified" for row in rows)
    return dict(
        tasks=len(rows),
        verified=wins,
        submitted=sum(row["exit"] == "Proposed" for row in rows),
        calls=len(calls),
        cost_cny=f"{cost:.8f}",
        cost_per_fix_cny=f"{cost / wins:.8f}" if wins else None,
        **{k: sum(c[k] for c in calls) for k in ("hit", "miss", "completion")},
        advised=[row["id"] for row in rows if any(c["checks"] for c in row["calls"])],
    )


def summary(rows):
    result = {}
    for group, labels in {**GROUPS, "all": TASKS}.items():
        by_arm = {a: [r for r in rows if r["id"] in labels and r["arm"] == a] for a in ARMS}
        good = {
            a: {r["id"] for r in group_rows if r["outcome"] == "verified"} for a, group_rows in by_arm.items()
        }
        result[group] = {a: total(by_arm[a]) for a in ARMS}
        result[group].update(
            gained=sorted(good["after"] - good["before"]), lost=sorted(good["before"] - good["after"])
        )
    return result


def verdict(row, control):
    if row["out_of_scope"]:
        return "scope"
    if row["exit"] != "Proposed":
        return "limit" if len(row["calls"]) == LIMIT else "no_submission"
    if not row["patch"]:
        return "no_change"
    return "verified" if b.passed(row["score"], control["fixed"]) else "tests_failed"


def audit(data, *, scored=True):
    from bench.deepseek_usage import money
    from bench.oss_results import fee, tariff

    check_lock(data)
    cfg, rows = data["protocol"], data["rows"]
    start, end = (datetime.fromisoformat(data[k]) for k in ("started_at", "finished_at"))
    require(datetime.fromisoformat(data["locked_at"]) <= start <= end, "Clock mismatch")
    require([(r["id"], r["arm"]) for r in rows] == list(schedule()), "Unpaired or reordered")
    first = {}
    costs = dict.fromkeys(ARMS, 0)
    for row in rows:
        label, arm = row["id"], row["arm"]
        calls = row["calls"]
        control = data["controls"][label]
        require(
            row["revision"] == REVISIONS[arm] and row["snapshot"] == control["snapshot"],
            "Wrong product or tree",
        )
        require(row["task_sha256"] == cfg["task_sha256"][label], "Wrong goal")
        require(0 < len(calls) <= LIMIT and not calls[0]["checks"], "Call count or first-turn intervention")
        initial = calls[0]["request_sha256"]
        require(first.setdefault(label, initial) == initial, "Unmatched first requests")
        for c in calls:
            t = datetime.fromisoformat(c["at"])
            require(start - timedelta(seconds=30) <= t <= end + timedelta(seconds=30), "Response outside run")
            require(c["model"] == cfg["model"] and c["tariff"] == tariff(t, cfg["holiday"]), "Model or price")
            require(re.fullmatch("[a-f0-9]{64}", c["request_sha256"]), "Missing request digest")
            require(
                all(type(c[k]) is int and c[k] >= 0 for k in ("hit", "miss", "prompt", "completion"))
                and c["hit"] + c["miss"] == c["prompt"] > 0
                and c["max_tokens"] in (480, 3072)
                and c["completion"] <= c["max_tokens"],
                "Invalid token counters",
            )
            require(
                isinstance(c["checks"], list)
                and set(c["checks"]) <= set(CHECKS)
                and (arm == "after" or not c["checks"]),
                "Unexpected advice",
            )
            cost = fee(c, c["tariff"])
            require(c["cost_cny"] == money(cost), "Unreconciled call")
            costs[arm] += cost
        require(
            digest(row["patch"]) == row["patch_sha256"]
            and bool(row["patch"]) == (row["candidate_sha256"] != tree_id({})),
            "Patch hash",
        )
        require(type(row["out_of_scope"]) is int and row["out_of_scope"] >= 0, "Bad scope")
        if scored:
            require(
                bool(row["score"]) == bool(row["patch"]) and row["outcome"] == verdict(row, control),
                "Wrong outcome",
            )
    require(Decimal(money(max(costs.values()))) <= Decimal(cfg["ceiling_each"]), "Budget exceeded")
    if scored:
        require(data["summary"] == summary(rows), "Summary mismatch")
    if "settlement" in data:
        bill = data["settlement"]
        amount = money(sum(costs.values()))
        require(bill["usage_cny"] == amount, "Bad settlement")
        close = abs(Decimal(amount) - Decimal(bill["balance_delta_cny"])) <= Decimal("0.01")
        require(close == bill["within_one_fen"], "Wrong balance check")


def verify(work, case, control):
    base, tests, fixed = b.fixtures(work, case)
    require(
        all(
            tree_id(v) == control[k]
            for k, v in zip(("snapshot", "hidden", "official"), (base, tests, fixed), strict=True)
        ),
        "Fixture mismatch",
    )
    return base, tests


def replay(work, data, jobs, *, check):
    from bench.oss_results import decode

    audit(data, scored=check)

    def run(row):
        label, arm = row["id"], row["arm"]
        case = CASES[label]
        control = data["controls"][label]
        base, tests = verify(work, case, control)
        changes = decode(case, base, row["patch"])
        require(tree_id(changes) == row["candidate_sha256"], "Could not rebuild patch")
        tag = f"{label}-{arm}"
        score = b.grade(work, base | tests | changes, debug=work / (tag + ".log")) if changes else None
        if check:
            require(score == row["score"], "Different test result " + tag)
        row["score"] = score
        row["outcome"] = verdict(row, control)
        write_json(work / (tag + "-score.json"), score)
        print(label, arm, row["outcome"], len(row["calls"]), flush=True)

    batches(data["rows"], run, jobs)
    data["summary"] = summary(data["rows"])
    audit(data)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("fetch", "controls", "score", "compare", "replay"))
    cli.add_argument("--work", type=Path)
    cli.add_argument("--report", type=Path, default=ARCHIVE)
    cli.add_argument("--jobs", type=int, default=2)
    args = cli.parse_args()
    if args.action != "compare" and not args.work:
        cli.error("Need --work")
    work = args.work.resolve() if args.work else None
    if args.action == "fetch":
        with environment(arrow=True):
            b.fetch(work)
    elif args.action == "controls":
        batches(list(CASES.values()), lambda c: b.control(work, c), args.jobs)
    elif args.action == "score":
        data = read(work / "trials.json")
        replay(work, data, args.jobs, check=False)
        write_json(work / "scored.json", data)
    else:
        data = read(args.report)
        audit(data)
        if args.action == "replay":
            replay(work, data, args.jobs, check=True)
        print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    main()

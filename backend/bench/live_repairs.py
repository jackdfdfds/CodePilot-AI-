"""Explicit, metered Flash experiment on synthetic projects only. Never applies a proposal."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.deepseek_usage import MODEL, PRICE_URL, RATES, Meter, balance, money  # noqa: E402
from bench.verify_repairs import CASES, MODULE, sources  # noqa: E402
from codepilot import ROOT, VERSION  # noqa: E402
from codepilot.agent import Runner, WorkbenchAgent  # noqa: E402
from codepilot.catalog import DEEPSEEK, Catalog  # noqa: E402
from codepilot.retrieval import SearchIndex  # noqa: E402
from codepilot.schema import CreateRequest, ProgressDecision, uid  # noqa: E402
from codepilot.store import Store  # noqa: E402
from codepilot.verification import docker_cli  # noqa: E402

PUBLIC = "test_solution.py"
HOLDOUT = "acceptance/test_edge.py"
GOAL = "修复 solution.py 中的 {name} 函数。{goal}。保留函数接口，只修改 solution.py，提交最小补丁。"
FIXTURES = "fc27796459d7c892f84a2cb8b6d48811e52a47f56e906757f08a530b63a71bd4"


class SinglePass(WorkbenchAgent):
    """Preload the two known small files and allow one proposal call."""

    def run(self, task="", **kwargs):
        project = self.env.project
        evidence = []
        for name in (MODULE, PUBLIC):
            content = project.observe(project.plan("read_file", {"file": name}))
            evidence.append(f"{name}\n{content}")
        self.model.max_calls = 1
        return super().run(task + "\n\n已授权读取的文件\n" + "\n\n".join(evidence), **kwargs)


class NoCorrection(WorkbenchAgent):
    def _check_progress(self):
        # Retain ordinary tool validation and permission checks.
        return


ARMS = {"direct": SinglePass, "no_correction": NoCorrection, "v5": WorkbenchAgent}


def order(index):
    # Rotate who goes first. Matched V5/no-correction pairs split first position 5:5.
    pair = ["no_correction", "v5"] if index % 2 == 0 else ["v5", "no_correction"]
    pair.insert(index % 3, "direct")
    return pair


def wait(store, task, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = store.get(task)
        if run.status == "waiting":
            if run.pending() or not run.rounds[-1].progress:
                raise RuntimeError("Unexpected request for authorization")
            store.decide_progress(
                task, ProgressDecision(round_number=run.rounds[-1].number, choice="continue")
            )
        elif run.status != "running" and not store.active():
            return run
        time.sleep(0.025)
    raise TimeoutError("Timed out waiting for benchmark task")


def score(report):
    if not report or report.status != "passed" or not report.before or not report.after:
        return False
    return (
        report.before.total == report.after.total == 3
        and report.before.failed > 0
        and report.fixed == report.before.failed
        and report.regressions == 0
        and report.after.passed == 3
        and report.after.acceptance_passed == report.after.acceptance == 1
        and not report.frozen_changes
    )


def trial(base, case, arm, meter, key):
    files = sources(case)
    project = base / "repair"
    project.mkdir()
    for name in (MODULE, PUBLIC):
        (project / name).write_bytes(files[name].encode())
    db = base / "bench.sqlite3"
    catalog = Catalog(db, key=key)
    goal = GOAL.format(name=case["signature"].split("(")[0], goal=case["goal"])
    with closing(Store(db, lambda: None)) as store, closing(SearchIndex(base / "index")) as index:
        runner = Runner(store, catalog, meter, search_index=index)
        runner.agent_type = ARMS[arm]
        req = CreateRequest(
            goal=goal,
            workspace_id=store.register(project).id,
            request_id=uid(),
            max_calls=4,
            provider=DEEPSEEK.id,
            model=MODEL,
            intent="edit",
            consent=True,
            allow_project=True,
        )
        first = len(meter.records)
        start = time.monotonic()
        run = wait(store, runner.start(req).id, 320)
        elapsed = round(1000 * (time.monotonic() - start))
        if meter.failure:
            raise RuntimeError(meter.failure)
        calls = meter.records[first:]
        if not calls or len(calls) > (1 if arm == "direct" else 4):
            raise RuntimeError("Unexpected call count")
        actions = [op for step in run.rounds for op in step.actions]
        submitted = run.exit_status == "Proposed" and bool(run.patch)
        row = dict(
            id=case["id"],
            arm=arm,
            submitted=submitted,
            verified=False,
            outcome="no_patch",
            model_ms=elapsed,
            calls=calls,
            tools=dict(Counter(op.tool for op in actions)),
            tool_errors=sum(op.status in {"failed", "rejected"} for op in actions),
            notices=[step.progress.kind for step in run.rounds if step.progress],
        )
        if not submitted:
            if run.status == "failed":
                row["outcome"] = "task_failed"
            return row
        patch = store.review_patch(run.id, catalog.secrets)["files"]
        if len(patch) != 1 or patch[0]["path"] != MODULE or patch[0]["kind"] != "modified":
            row["outcome"] = "scope_violation"
            return row
        candidate = patch[0]["after"]
        row["patch_sha256"] = hashlib.sha256(candidate.encode()).hexdigest()
        row["matches_reference"] = candidate == files[MODULE].replace(
            "return " + case["original"], "return " + case["correct"]
        )
        # Physically absent from the agent workspace for every inference request.
        (project / HOLDOUT).parent.mkdir()
        (project / HOLDOUT).write_bytes(files[HOLDOUT].encode())
        store.verify_patch(run.id, run.revision, catalog.secrets)
        checked = wait(store, run.id, 130)
        result = checked.verification
        if checked.patch.status != "pending" or not result:
            raise RuntimeError("Unexpected review state")
        if {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()} != {
            name: body.encode() for name, body in files.items()
        }:
            raise RuntimeError("The fixture changed")
        row["verification"] = result.model_dump(exclude={"started_at", "snapshot", "message"})
        row["verified"] = score(result)
        row["outcome"] = (
            "verified"
            if row["verified"]
            else ("tests_failed" if result.status == "failed" else "insufficient_evidence")
        )
        return row


def summary(rows):
    stats = {}
    for arm in ARMS:
        items = [r for r in rows if r["arm"] == arm]
        if not items:
            continue
        calls = [c for r in items for c in r["calls"]]
        charge = sum(Decimal(c["cost_cny"]) for c in calls)
        passes = sum(r["verified"] for r in items)
        stats[arm] = dict(
            tasks=len(items),
            submitted=sum(r["submitted"] for r in items),
            verified=passes,
            calls=len(calls),
            tool_errors=sum(r["tool_errors"] for r in items),
            notices=dict(Counter(n for r in items for n in r["notices"])),
            median_model_ms=median(r["model_ms"] for r in items),
            cost_cny=str(charge),
            per_verified_cny=f"{charge / passes:.8f}" if passes else None,
            **{k: sum(r[k] for r in calls) for k in ("prompt", "completion", "hit", "miss")},
        )
    return stats


def balance_samples(initial, key, recheck):
    """Record only deltas. A later observation cannot identify individual charges."""
    for delay in [2, 58, 120] if recheck else [2]:
        time.sleep(delay)
        yield {
            "at": datetime.now(timezone.utc).isoformat(),
            "delta_cny": str(initial - balance(key)),
        }


def run(output, budget, tariff, *, recheck=False):
    raw = CASES.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != FIXTURES:
        raise ValueError("Unexpected fixture version")
    key = os.environ.get(DEEPSEEK.env, "").strip()
    if not key:
        raise RuntimeError("Set DEEPSEEK_API_KEY for the official DeepSeek endpoint")
    meter = Meter(tariff, budget)
    base = ROOT / ".state"
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        _, image = docker_cli(Path(tmp) / "config")
    initial = balance(key)
    if initial < budget:
        raise RuntimeError("Insufficient available balance for selected budget")
    report = dict(
        version=VERSION,
        mode="live",
        model=MODEL,
        fixture_sha256=FIXTURES,
        image=image,
        started_at=datetime.now(timezone.utc).isoformat(),
        tariff=tariff,
        price_url=PRICE_URL,
        cny_per_million=[str(Decimal(n) / 100) for n in RATES[tariff]],
        budget_cny=str(budget),
        parameters=dict(
            thinking="disabled",
            temperature="provider default",
            output_limit=DEEPSEEK.output_limit,
            call_limits={"direct": 1, "no_correction": 4, "v5": 4},
            goal_template=GOAL,
        ),
        rows=[],
        complete=False,
    )
    # Refuse to overwrite a run. Checkpoint only counters and fixture identifiers.
    with output.open("x", encoding="utf-8") as file:
        print(json.dumps(report, ensure_ascii=False), file=file)
    temp = output.with_suffix(".pending-" + uid())

    def save():
        report["summary"] = summary(report["rows"])
        report["cost_cny"] = money(meter.spent)
        temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temp.replace(output)

    for i, case in enumerate(json.loads(raw)):
        for arm in order(i):
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                row = trial(Path(tmp), case, arm, meter, key)
            report["rows"].append(row)
            save()
            print(
                len(report["rows"]),
                case["id"],
                arm,
                row["outcome"],
                len(row["calls"]),
                money(meter.spent),
                flush=True,
            )
            if row.get("verification", {}).get("image", image) != image:
                raise RuntimeError("Image changed during the experiment")
            if row["outcome"] == "insufficient_evidence" and not row["verification"].get("before"):
                raise RuntimeError("The test environment could not reproduce the baseline")
    report["complete"] = True
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    save()
    for sample in balance_samples(initial, key, recheck):
        report.setdefault("balance_samples", []).append(sample)
        report["account_delta_cny"] = sample["delta_cny"]
        save()
        if abs(Decimal(sample["delta_cny"]) - Decimal(report["cost_cny"])) >= Decimal("0.01"):
            print("Account delta differs from token pricing. Check the provider statement.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", required=True, help="Make billable calls to DeepSeek"
    )
    parser.add_argument("--tariff", required=True, choices=RATES)
    parser.add_argument("--budget-cny", required=True, type=Decimal)
    parser.add_argument(
        "--recheck-balance",
        action="store_true",
        help="Also sample balance deltas about 1 and 3 minutes after the final trial (no more inference)",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.output, args.budget_cny, args.tariff, recheck=args.recheck_balance)


if __name__ == "__main__":
    main()

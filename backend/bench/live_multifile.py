"""Run the paired multi-module experiment on synthetic data only. Explicitly opt in to billing."""

import argparse
import json
import os
import re
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.check_multifile import BASELINE, check, validate  # noqa: E402
from bench.deepseek_usage import MODEL, PRICE_URL, RATES, SCALE, Meter, balance, money  # noqa: E402
from bench.live_repairs import NoCorrection, wait  # noqa: E402
from bench.multifile_cases import HIDDEN  # noqa: E402
from bench.multifile_metrics import (  # noqa: E402
    EXPERIMENTS,
    LIMIT,
    PRESERVATION,
    UNIFIED,
    canonical,
    policies,
    prompt,
    prompt_digest,
    schedule,
    summary,
    trace,
    verified,
)
from codepilot import ROOT, VERSION  # noqa: E402
from codepilot.agent import INTERFACE_HINT, RETRY_HINT, Runner, WorkbenchAgent  # noqa: E402
from codepilot.app import create_app  # noqa: E402
from codepilot.catalog import DEEPSEEK, Catalog, sensitive  # noqa: E402
from codepilot.interfaces import (  # noqa: E402
    CONTRACT_HINT,
    EXAMPLE_HINT,
    HEADER_NOTE,
    RECORD_NOTE,
    SEGMENT_NOTE,
    STATE_NOTE,
)
from codepilot.providers import AUTO_SYSTEM  # noqa: E402
from codepilot.retrieval import SearchIndex  # noqa: E402
from codepilot.schema import CreateRequest, uid  # noqa: E402
from codepilot.store import Store  # noqa: E402
from codepilot.verification import docker_cli  # noqa: E402

STRESS_SHA256 = "9f2e222dc1d6b882ba7847dbab08a780823324dcf6336b5ce17eda003feedb2b"
RECOVERY_SHA256 = "46dbd9cb435b3fcdf5fae37f34917e438b4734af3ffe1ce9be8283562e404fb1"
FOCUS_SHA256 = "a35a18ce2e58eeee5d1442e42a93dc7556f1d73de5db70e2cc61ccab8a027ccf"
EXAMPLES_SHA256 = "d2d07395d5dc8ec2f23336e1dfc1bb19ab71c443c7054346b372a3b8cba54cb8"
PINNED = {
    "stress": STRESS_SHA256,
    "recovery": RECOVERY_SHA256,
    "recovery-stress": STRESS_SHA256,
    "completion": RECOVERY_SHA256,
    "contracts": RECOVERY_SHA256,
    "contracts-stress": STRESS_SHA256,
    "contracts-focus": FOCUS_SHA256,
    "contracts-examples": EXAMPLES_SHA256,
    "preserve-focus": "361c1a939f52e56a70e6438c79f913090d44fc857937c79f81ac65434a13980e",
    "preserve-scope": "4f3dbf6d897811a79a08c417ad65326c2c64c978e9e8ca1d62525bd4ec616932",
    "preserve-final": "49bdf2159360f6406467bcd69b1f0b06be7dc68c2916e495dcd03e9f5c925754",
    "unified": RECOVERY_SHA256,
    "unified-stress": STRESS_SHA256,
}
PARAMETERS = dict(
    thinking="disabled",
    temperature=0,
    max_calls=LIMIT,
    output_limit=DEEPSEEK.output_limit,
    pause_choice="continue",
    retrieval="local lexical index",
    automatic_project_access=True,
)


def parameters(experiment):
    if experiment not in UNIFIED:
        return PARAMETERS
    return dict(
        PARAMETERS,
        intent="auto",
        entrypoint="POST /api/runs",
        baseline="9d505b78dbf6747c0865e311b7b2873389ed7525",
        treatment="guarded-dictionary-reset",
        system_sha256=canonical(AUTO_SYSTEM),
    )


def now():
    return datetime.now(timezone.utc).isoformat()


class PairedMeter(Meter):
    """Set the same decoding temperature in both arms and attest actual hint delivery."""

    def __init__(self, tariff, budget, *, send=None, experiment="main"):
        self.unified = experiment in UNIFIED
        self.preserve = experiment in PRESERVATION or self.unified
        self.header_checks = experiment == "preserve-final" or self.unified
        self.examples = experiment == "contracts-examples" or self.preserve
        self.contracts = experiment.startswith("contracts") or self.preserve
        self.completion = experiment == "completion" or self.contracts
        self.inspect_tools = "before" in policies(experiment)
        super().__init__(tariff, budget, max_requests=LIMIT * len(list(schedule(experiment))), send=send)

    def handle_request(self, request):
        body = json.loads(request.content)
        body["temperature"] = PARAMETERS["temperature"]
        hint = any(
            msg["role"] == "user"
            and str(msg["content"]).startswith("连续 ")
            and "不要重复相同操作" in str(msg["content"])
            for msg in body["messages"]
        )
        adjusted = httpx.Request(
            request.method,
            request.url,
            json=body,
            extensions=request.extensions,
            headers={"Authorization": request.headers["Authorization"]},
        )
        response = super().handle_request(adjusted)
        self.records[-1].update(guidance=hint, request_sha256=canonical(body))
        if self.inspect_tools:
            extra = [m["content"] for m in body["messages"][2:] if m["role"] == "user"]
            self.records[-1].update(
                budget_hint=any("含本次还剩" in text for text in extra),
                batch_hint=any("项未执行。" in text for text in extra),
            )
            if self.completion:
                self.records[-1].update(
                    interface_hint=any(INTERFACE_HINT in text or CONTRACT_HINT in text for text in extra),
                    retry_hint=any(RETRY_HINT in text for text in extra),
                    last_lookup_hint=any("这是最后一次查询机会" in text for text in extra),
                    final_hint=any("查询已结束。" in text for text in extra),
                )
                if self.contracts:
                    self.records[-1]["contract_hint"] = any(CONTRACT_HINT in text for text in extra)
                if self.examples:
                    self.records[-1]["example_hint"] = any(EXAMPLE_HINT in text for text in extra)
                if self.preserve:
                    self.records[-1].update(
                        record_hint=any(RECORD_NOTE in text for text in extra),
                        segment_hint=any(SEGMENT_NOTE in text for text in extra),
                    )
                if self.header_checks:
                    self.records[-1]["header_hint"] = any(HEADER_NOTE in text for text in extra)
                if self.unified:
                    self.records[-1].update(
                        auto_system=body["messages"][0]["content"] == AUTO_SYSTEM,
                        state_hint=any(STATE_NOTE in text for text in extra),
                        auto_final=any("这是最后一次请求，不能再查询。" in text for text in extra),
                    )
        return response


class ArchivedAgent(WorkbenchAgent):
    """Do not introduce new boundary or search advice into the frozen experiments."""

    boundary_checks = False


class ArchivedNoCorrection(NoCorrection):
    boundary_checks = False


class PilotAgent(ArchivedAgent):
    """First iteration used a generic reminder, without concrete cross-module evidence."""

    patch_repeat_instruction = ""

    def interface_hint(self, selected):
        return INTERFACE_HINT


class ContractAgent(ArchivedAgent):
    """Second iteration: report the visible signatures and shapes without the example-based checks."""

    interface_examples = False


class ExampleAgent(ArchivedAgent):
    """Previous release. Retain all interface examples but no split/record preservation guidance."""

    interface_examples = True
    preserve_boundaries = False


class BeforeStateChecks(ArchivedAgent):
    """The unified policy at 9d505b7, with all prior CSV and route checks enabled."""

    state_checks = False


class BoundaryAgent(BeforeStateChecks):
    """First preservation trial, before specializing the two parsing entry points."""

    header_checks = False


class BeforeCompletion(ArchivedAgent):
    """The previous default. Keep narrowed lookups, credit reminders and pause handling."""

    def __init__(self, model, env, policy):
        env.project.completion_guidance = False
        super().__init__(model, env, policy)


class BeforeRecovery(BeforeCompletion):
    """Preserve V5's repeat warnings and pauses, but use the original strict decoder and budget."""

    def __init__(self, model, env, policy):
        model.edit_recovery = False
        super().__init__(model, env, policy)


def completion_trace(steps, run):
    """Log only anonymous approved file identities and coarse, fixed failure categories."""
    files = {}
    for step, item in zip(run.rounds, steps, strict=True):
        for action, op in zip(step.actions, item["ops"], strict=True):
            if action.tool == "read_file" and op["outcome"] == "data":
                op["read_id"] = files.setdefault(action.file, len(files) + 1)
        rejected = next(
            (op.warning for op in step.actions if op.tool == "propose_patch" and op.status == "failed"),
            None,
        )
        if step is run.rounds[-1] and (run.error or "").startswith("没有生成变更"):
            rejected = run.error
        if rejected:
            item["rejection"] = next(
                (
                    tag
                    for text, tag in (
                        ("未匹配或不唯一", "unmatched_or_ambiguous"),
                        ("未匹配原文", "unmatched"),
                        ("原文不唯一", "ambiguous"),
                        ("新旧内容相同", "unchanged"),
                        ("非空且有变化", "invalid_replace"),
                        ("重叠", "overlap"),
                        ("完整读取", "read_range"),
                        ("获准读取", "unread"),
                        ("请提交 summary", "schema"),
                    )
                    if text in rejected
                ),
                "other",
            )


def trial(base, case, scenario, arm, meter, key, controls, candidates):
    project = base / "repair"
    for name, raw in case.tree().items():
        path = project / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(raw)
    db = base / "bench.sqlite3"
    with ExitStack() as stack:
        if meter.unified:
            # Exercise the same route and local workspace registration as the composer.
            # Only the in-process web client is local; the metered provider transport is live.
            app = create_app(db_path=db, key=key, transport=meter)
            client = stack.enter_context(TestClient(app, base_url="http://127.0.0.1"))
            store, catalog, runner = app.state.store, app.state.catalog, app.state.runner
            app.state.search_index.vectors.model_dir = base / "absent"
            check(client.get("/api/bootstrap").json()["unified_tasks"], "Unified entry unavailable")
            workspace = client.post("/api/workspaces", json={"path": str(project.resolve())})
            workspace_id = workspace.raise_for_status().json()["id"]
        else:
            catalog = Catalog(db, key=key)
            store = stack.enter_context(closing(Store(db, lambda: None)))
            index = stack.enter_context(closing(SearchIndex(base / "index", model_dir=base / "absent")))
            runner = Runner(store, catalog, meter, search_index=index)
            workspace_id = store.register(project).id
        treatment = ExampleAgent if meter.examples else ContractAgent if meter.contracts else PilotAgent
        runner.agent_type = {
            "on": ArchivedAgent,
            "off": ArchivedNoCorrection,
            "before": BeforeCompletion if meter.completion else BeforeRecovery,
            "after": treatment if meter.completion else BeforeCompletion,
        }[arm]
        if meter.unified:
            runner.agent_type = {"before": BeforeStateChecks, "after": ArchivedAgent}[arm]
        elif meter.preserve:
            updated = BeforeStateChecks if meter.header_checks else BoundaryAgent
            runner.agent_type = {"before": ExampleAgent, "after": updated}[arm]
        req = CreateRequest(
            goal=prompt(case, scenario),
            workspace_id=workspace_id,
            request_id=uid(),
            max_calls=LIMIT,
            provider=DEEPSEEK.id,
            model=MODEL,
            intent="auto" if meter.unified else "edit",
            consent=True,
            allow_project=True,
        )
        first = len(meter.records)
        start = time.monotonic()
        if meter.unified:
            created = client.post("/api/runs", json=req.model_dump(mode="json")).raise_for_status().json()
            check(created["intent"] == "auto", "Unexpected creation intent")
            task_id = created["id"]
        else:
            task_id = runner.start(req).id
        run = wait(store, task_id, 600)
        elapsed = round(1000 * (time.monotonic() - start))
        if meter.failure:
            raise RuntimeError(meter.failure)
        calls = meter.records[first:]
        check(0 < len(calls) <= LIMIT, "Invalid number of responses")
        submitted = run.exit_status == "Proposed" and bool(run.patch)
        row = dict(
            id=case.id,
            scenario=scenario,
            arm=arm,
            probe=case.probe if scenario != "regular" else None,
            submitted=submitted,
            verified=False,
            model_ms=elapsed,
            calls=calls,
            trace=trace(case, run),
            outcome="task_failed" if run.status == "failed" else "no_patch",
        )
        if meter.unified:
            check(run.intent == "auto" and calls[0]["auto_system"], "Unified request did not reach provider")
            row["intent"] = run.intent
        if meter.inspect_tools:
            for step, item in zip(run.rounds, row["trace"], strict=True):
                item["narrowed"] = bool(step.note)
        if meter.completion:
            completion_trace(row["trace"], run)
        if run.status == "failed":
            # Classify fixed application messages only. Never retain model text.
            row["failure_kind"] = next(
                (
                    tag
                    for prefix, tag in (
                        ("模型超出本次允许的工具调用范围", "tool_scope"),
                        ("工具调用格式无效", "tool_format"),
                        ("工具调用编号无效", "tool_id"),
                        ("没有生成变更", "proposal_rejected"),
                        ("回复触及长度上限", "truncated"),
                        ("已达到模型请求上限", "limit"),
                        ("工具不在授权范围", "unknown_tool"),
                        ("路径超出授权范围", "path"),
                        ("模型返回格式无法识别", "format"),
                        ("任务意外中断", "unexpected"),
                    )
                    if (run.error or "").startswith(prefix)
                ),
                "other",
            )
        if not submitted:
            return row
        patch = store.review_patch(run.id, catalog.secrets)["files"]
        if not patch or any(f["path"] not in case.files or f["kind"] != "modified" for f in patch):
            row["outcome"] = "scope_violation"
            return row
        candidate = {f["path"]: f["after"] for f in patch}
        check(not any(sensitive(body, catalog.secrets) for body in candidate.values()), "Unsafe candidate")
        row.update(changed=sorted(candidate), patch_sha256=canonical(candidate))
        candidates[row["patch_sha256"]] = candidate
        # The model is finished. Only now construct the acceptance suite on disk.
        tree = case.tree(include_hidden=True)
        (project / HIDDEN).parent.mkdir()
        (project / HIDDEN).write_bytes(tree[HIDDEN])
        store.verify_patch(run.id, run.revision, catalog.secrets)
        checked = wait(store, run.id, 140)
        check(checked.patch.status == "pending" and checked.verification, "Unexpected review state")
        check(
            {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()}
            == tree,
            "Original synthetic project changed",
        )
        result = checked.verification.model_dump(exclude={"started_at", "snapshot", "message"})
        row["verification"] = result
        row["verified"] = verified(result, controls["cases"][case.id]["original"], controls["image"])
        row["outcome"] = (
            "verified"
            if row["verified"]
            else ("tests_failed" if result["status"] == "failed" else "insufficient_evidence")
        )
        return row


def settle(key, initial, report, save):
    # Account deltas are rounded, possibly delayed and shared with other clients.
    # Do not log a balance, and never resubmit inference to reconcile it.
    start = time.monotonic()
    for seconds in (2, 60, 180, 300, 600):
        time.sleep(max(0, start + seconds - time.monotonic()))
        try:
            delta = initial - balance(key)
        except (httpx.HTTPError, ValueError, KeyError):
            continue
        report.setdefault("balance_samples", []).append(dict(at=now(), delta_cny=str(delta)))
        save()
        print(f"Account delta after {seconds}s: {delta} CNY", flush=True)
        if abs(
            delta - (Decimal(report["cost_cny"]) - Decimal(report.get("balance_base_cny", "0")))
        ) < Decimal("0.01"):
            break


def publish_checkpoint(temp, output):
    """A Windows reader can briefly prevent replacement. Retry the rename, never a model call."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6):
        try:
            temp.replace(output)
            return
        except PermissionError:
            time.sleep(delay)
    temp.replace(output)


def restore_checkpoint(path, controls, meter, experiment, budget):
    """Keep all metered usage after a connect failure or a fully written unpublished checkpoint."""
    from bench.audit_multifile import audit

    data = json.loads(path.read_text(encoding="utf8"))
    check(
        meter.completion
        and data.get("experiment") == experiment
        and data["version"] == VERSION
        and data["tariff"] == meter.tariff
        and Decimal(data["budget_cny"]) == budget,
        "Checkpoint protocol mismatch",
    )
    pending = bool(re.fullmatch(r"\.pending-[0-9a-f]{32}", path.suffix))
    audit(data, controls, checkpoint=True, pending_write=pending)
    if pending:
        previous = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
        fields = {"rows", "summary", "candidates", "cost_cny"}
        check(
            {k: v for k, v in data.items() if k not in fields}
            == {k: v for k, v in previous.items() if k not in fields}
            and data["rows"]
            and previous["rows"] == data["rows"][:-1]
            and previous["candidates"]
            == {
                r["patch_sha256"]: data["candidates"][r["patch_sha256"]]
                for r in previous["rows"]
                if "patch_sha256" in r
            },
            "Pending save does not extend the published checkpoint",
        )
        data.setdefault("save_stops", []).append(len(data["rows"]))
    else:
        data.setdefault("network_stops", []).append(dict(data.pop("interrupted"), position=len(data["rows"])))
    data["balance_base_cny"] = data["cost_cny"]
    meter.records.extend(c for row in [*data["rows"], *data.get("network_stops", [])] for c in row["calls"])
    meter.spent = int(Decimal(data["cost_cny"]) * SCALE)
    return data


def run(output, tariff, budget, experiment="main", resume_from=None):
    controls = validate(json.loads(BASELINE.read_text(encoding="utf8")))
    if experiment in PINNED:
        check(prompt_digest(experiment) == PINNED[experiment], "Unexpected experiment prompts")
    meter = PairedMeter(tariff, budget, experiment=experiment)
    check(not output.exists() and output.parent.is_dir(), "Choose a new output file")
    restored = restore_checkpoint(resume_from, controls, meter, experiment, budget) if resume_from else None
    if restored and len(restored["rows"]) == len(list(schedule(experiment))):
        # Only the final rename failed. Publish the verified rows locally, even
        # when the user no longer has credentials, connectivity or Docker.
        restored.update(complete=True, finished_at=now())
        with output.open("x", encoding="utf8") as file:
            print(json.dumps(restored, ensure_ascii=False, indent=2), file=file)
        return
    key = os.environ.get(DEEPSEEK.env, "").strip()
    check(key, "Missing DeepSeek credential")
    base = ROOT / ".state"
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        _, image = docker_cli(Path(tmp) / "config")
        check(image == controls["image"], "Docker image differs from controls")
    initial = balance(key)
    check(initial >= budget, "Insufficient available balance")
    report = dict(
        mode="paired-live",
        version=VERSION,
        model=MODEL,
        parameters=parameters(experiment),
        corpus_sha256=controls["corpus_sha256"],
        image=image,
        started_at=now(),
        price_url=PRICE_URL,
        tariff=tariff,
        budget_cny=str(budget),
        cny_per_million=[str(Decimal(n) / 100) for n in RATES[tariff]],
        rows=[],
        candidates={},
        complete=False,
    )
    if experiment in PINNED:
        report.update(experiment=experiment, prompt_sha256=PINNED[experiment])
    if restored:
        report = restored
    with output.open("x", encoding="utf8") as file:
        print(json.dumps(report), file=file)
    temp = output.with_suffix(".pending-" + uid())

    def save():
        report["summary"] = summary(report["rows"], tariff, experiment)
        report["cost_cny"] = money(meter.spent)
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        publish_checkpoint(temp, output)

    for case, scenario, arm in list(schedule(experiment))[len(report["rows"]) :]:
        first = len(meter.records)
        try:
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                row = trial(Path(tmp), case, scenario, arm, meter, key, controls, report["candidates"])
        except Exception as exc:
            report["interrupted"] = dict(
                id=case.id,
                scenario=scenario,
                arm=arm,
                reason=meter.failure or type(exc).__name__,
                calls=meter.records[first:],
            )
            save()
            raise
        report["rows"].append(row)
        save()
        print(
            len(report["rows"]),
            case.id,
            scenario,
            arm,
            row["outcome"],
            len(row["calls"]),
            sum(c["guidance"] for c in row["calls"]),
            money(meter.spent),
            flush=True,
        )
        result = row.get("verification")
        if result:
            check(
                result["image"] == image and result["before"] == controls["cases"][case.id]["original"],
                "Unexpected verification environment or baseline",
            )
    report.update(complete=True, finished_at=now())
    save()
    settle(key, initial, report, save)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", required=True, help="Allow real, billable inference"
    )
    parser.add_argument("--experiment", choices=EXPERIMENTS, default="main")
    parser.add_argument("--tariff", required=True, choices=RATES)
    parser.add_argument("--budget-cny", type=Decimal, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--resume-from", type=Path, help="Use a connection checkpoint or an unpublished .pending-* file"
    )
    args = parser.parse_args()
    run(args.output, args.tariff, args.budget_cny, args.experiment, args.resume_from)


if __name__ == "__main__":
    main()

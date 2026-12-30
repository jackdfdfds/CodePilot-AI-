"""Meter two real, isolated CodePilot revisions against the locked historical cases."""

import argparse
import io
import json
import secrets
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import oss_transfer as p  # noqa: E402
from bench.oss_suite import ROOT, digest, git, require, tree_id, write_json  # noqa: E402


def verify_revisions():
    diff = git(
        ROOT, "diff", "--name-only", *p.REVISIONS.values(), "--", "backend/codepilot", "backend/vendor"
    )
    require(
        set(diff.decode().splitlines())
        == {"backend/codepilot/agent.py", "backend/codepilot/local_checks.py"},
        "Unrelated product changes",
    )
    require(
        git(ROOT, "show", p._PIN + ":backend/bench/oss_transfer.json")
        == (p.HERE / "oss_transfer.json").read_bytes().replace(b"\r\n", b"\n"),
        "Changed transfer set",
    )
    require(
        not git(
            ROOT,
            "diff",
            "--name-only",
            p.b.SPEC["codepilot"],
            p.REVISIONS["before"],
            "--",
            "backend/codepilot",
            "backend/vendor",
        ),
        "Different baseline",
    )


def export_product(revision, folder):
    """Extract only trusted, pinned CodePilot code. Never import benchmark subject repositories."""
    require(revision in p.REVISIONS.values() and "codepilot" not in sys.modules, "Need a clean process")
    raw = git(ROOT, "archive", "--format=zip", revision, "backend/codepilot", "backend/vendor")
    with ZipFile(io.BytesIO(raw)) as stream:
        for entry in stream.infolist():
            if entry.is_dir():
                continue
            require(
                entry.filename.startswith(("backend/codepilot/", "backend/vendor/"))
                and p.b.safe(entry.filename),
                "Unexpected product file",
            )
            path = folder / entry.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as dest:
                dest.write(stream.read(entry))
    sys.path.insert(0, str(folder / "backend"))
    import codepilot.agent
    from codepilot.upstream import DefaultAgent

    require(codepilot.ROOT.resolve() == folder, "Wrong application package")
    vendor = Path(sys.modules[DefaultAgent.__module__].__file__).resolve()
    require(vendor.is_relative_to(folder / "backend/vendor"), "Wrong vendor")


def one(work, label, arm, fingerprint, *, smoke):
    # This function always runs in a fresh -I -B child. Load the selected version
    # before importing any of the existing workbench measurement adapters.
    name = "smoke-" + arm + "-" + secrets.token_hex(4) if smoke else label + "-" + arm
    folder = work / name
    folder.mkdir()
    revision = p.REVISIONS[arm]
    export_product(revision, folder / "product")
    from bench import oss_live as live
    from bench.oss_results import decode, encode, fee

    if smoke:
        control = p.read(work / "S3-control.json")
        prev = []
        key, budget, holiday = live.OFFLINE, Decimal(1), False
    else:
        data = p.read(work / "checkpoint.json")
        p.check_lock(data)
        require(
            fingerprint == data["protocol_sha256"] and (work / "private-balance").is_file(),
            "Unconfirmed trial",
        )
        prev = data["rows"]
        require(
            [(r["id"], r["arm"]) for r in prev] + [(label, arm)] == list(p.schedule())[: len(prev) + 1],
            "Out of order",
        )
        control = data["controls"][label]
        key, budget, holiday = (
            live.api_key(),
            Decimal(data["protocol"]["ceiling_each"]),
            data["protocol"]["holiday"],
        )

    markers = {}
    if arm == "after":
        from codepilot import local_checks

        markers = dict(
            zip(
                p.CHECKS,
                (
                    local_checks.DATE_CHECK,
                    local_checks.ZONE_CHECK,
                    local_checks.FALLBACK_CHECK,
                    local_checks.FLOW_CHECK,
                ),
                strict=True,
            )
        )

    class TrialMeter(live.ArmMeter):
        def handle_request(self, request):
            turns = json.loads(request.content)["messages"]
            self.checks = [
                k
                for k, note in markers.items()
                if any(m.get("role") == "user" and note in m.get("content", "") for m in turns[2:])
            ]
            return super().handle_request(request)

    def save():
        meter.records[-1]["checks"] = meter.checks
        write_json(folder / "requests.json", meter.records)

    meter = TrialMeter("codepilot", key, budget, holiday, save)
    meter.spent = sum(fee(c, c["tariff"]) for r in prev if r["arm"] == arm for c in r["calls"])
    meter.max_requests = p.LIMIT
    meter.goal = p.goal(label)
    case = p.CASES[label]
    with p.environment(arrow=case["project"] == "arrow"):
        base, _ = p.verify(work, case, control)
        start = time.monotonic()
        status, changes = live.codepilot(folder, base, meter)
        require(not meter.failure and 0 < len(meter.records) <= p.LIMIT, "Incomplete measurement")
        require(
            isinstance(status, str) and len(status) <= 72 and not live.sensitive(status, key),
            "Unknown status",
        )
        edits = {
            k: v for k, v in changes.items() if v is not None and p.b.allowed(case, base, k) and v != base[k]
        }
        out = sum(v is None or not p.b.allowed(case, base, k) for k, v in changes.items())
        require(
            not any(live.sensitive(raw.decode(), key) for raw in edits.values()), "Unexpected sensitive data"
        )
        delta = encode(base, edits)
        require(decode(case, base, delta) == edits, "Patch mismatch")
        row = dict(
            id=label,
            arm=arm,
            revision=revision,
            exit=status,
            task_sha256=digest(meter.goal.encode()),
            snapshot=tree_id(base),
            out_of_scope=out,
            patch=delta,
            patch_sha256=digest(delta),
            candidate_sha256=tree_id(edits),
            calls=meter.records,
            elapsed_ms=round(1000 * (time.monotonic() - start)),
        )
    if smoke:
        expected = base[live.DEMO_PATH].replace(b"import re\n", b"import re  # offline\n", 1)
        require(
            status == "Proposed" and len(meter.records) == 2 and edits == {live.DEMO_PATH: expected},
            "Smoke test failed",
        )
        print(arm, revision[:7], status, "offline", row["calls"][0]["request_sha256"], flush=True)
    else:
        write_json(folder / "row.json", row)


def worker(work, label, arm, fingerprint=None):
    cmd = [
        sys.executable,
        "-I",
        "-B",
        str(Path(__file__).resolve()),
        "_one",
        str(work),
        "--label",
        label,
        "--arm",
        arm,
    ]
    if fingerprint:
        cmd.extend(["--confirm", fingerprint])
    subprocess.run(cmd, check=True, timeout=1600)


def lock(work, holiday):
    from bench.oss_live import now

    verify_revisions()
    controls = {}
    for label in p.TASKS:
        controls[label] = p.read(work / (label + "-control.json"))
        with p.environment(arrow=p.CASES[label]["project"] == "arrow"):
            p.verify(work, p.CASES[label], controls[label])
    cfg = p.config(controls, holiday=holiday)
    data = dict(locked_at=now(), controls=controls, protocol=cfg, protocol_sha256=digest(cfg), rows=[])
    with (work / "locked.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    print("Frozen", data["protocol_sha256"])


def live_run(work, fingerprint):
    from bench.oss_live import api_key, balance, now

    verify_revisions()
    data = p.read(work / "locked.json")
    p.check_lock(data)
    require(fingerprint == data["protocol_sha256"] and not data["rows"], "Unconfirmed run")
    require(not (work / "checkpoint.json").exists(), "A run already exists")
    initial = balance(api_key())
    require(initial >= 2 * Decimal(data["protocol"]["ceiling_each"]), "Insufficient funds")
    with (work / "private-balance").open("x", encoding="ascii") as file:
        file.write(str(initial))
    data["started_at"] = now()
    write_json(work / "checkpoint.json", data)
    first = {}
    for label, arm in p.schedule():
        print("Starting", label, arm, flush=True)
        worker(work, label, arm, fingerprint)
        folder = work / (label + "-" + arm)
        row = p.read(folder / "row.json")
        calls = row["calls"]
        require(calls == p.read(folder / "requests.json"), "Missing request")
        data["rows"].append(row)
        write_json(work / "checkpoint.json", data)
        initial_hash = calls[0]["request_sha256"]
        require(first.setdefault(label, initial_hash) == initial_hash, "First request mismatch")
        print(
            label,
            arm,
            row["exit"],
            len(calls),
            sum(Decimal(c["cost_cny"]) for c in calls),
            sorted({name for c in calls for name in c["checks"]}),
            flush=True,
        )
    data["finished_at"] = now()
    p.audit(data, scored=False)
    write_json(work / "trials.json", data)
    print("All paid trials recorded.")


def reconcile(work):
    from bench.oss_live import api_key, balance, now

    data = p.read(work / "scored.json")
    p.audit(data)
    spent = Decimal((work / "private-balance").read_text("ascii")) - balance(api_key())
    usage = sum(Decimal(data["summary"]["all"][a]["cost_cny"]) for a in p.ARMS)
    data["settlement"] = dict(
        at=now(),
        balance_delta_cny=str(spent),
        usage_cny=f"{usage:.8f}",
        within_one_fen=abs(spent - usage) <= Decimal("0.01"),
    )
    p.audit(data)
    write_json(work / "report.json", data)
    print(json.dumps(data["settlement"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("smoke", "lock", "live", "reconcile", "_one"))
    cli.add_argument("work", type=Path)
    cli.add_argument("--arm", choices=p.ARMS)
    cli.add_argument("--label", choices=p.TASKS)
    cli.add_argument("--confirm")
    cli.add_argument("--holiday", action="store_true")
    args = cli.parse_args()
    work = args.work.resolve()
    if args.action == "_one":
        require(args.arm and args.label, "Missing arm or case")
        one(work, args.label, args.arm, args.confirm, smoke=not args.confirm)
    elif args.action == "smoke":
        verify_revisions()
        for arm in p.ARMS:
            worker(work, "S3", arm)
    elif args.action == "lock":
        lock(work, args.holiday)
    elif args.action == "live":
        live_run(work, args.confirm)
    else:
        reconcile(work)


if __name__ == "__main__":
    main()

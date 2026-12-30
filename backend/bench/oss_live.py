"""Paired real-repository run with the original mini interpreter and the pinned CodePilot web entry."""

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.deepseek_usage import MODEL, Meter, balance, money  # noqa: E402
from bench.live_repairs import wait  # noqa: E402
from bench.oss_results import (  # noqa: E402
    ARMS,
    LIMIT,
    audit,
    decode,
    encode,
    fee,
    goal,
    protocol,
    schedule,
    tariff,
    verify_tree,
)
from bench.oss_suite import (  # noqa: E402
    CASES,
    HERE,
    ROOT,
    SPEC,
    allowed,
    digest,
    fixtures,
    git,
    payload,
    require,
    tree_id,
    write_json,
)
from codepilot.app import create_app  # noqa: E402
from codepilot.catalog import DEEPSEEK, sensitive  # noqa: E402
from codepilot.providers import AUTO_SYSTEM  # noqa: E402
from codepilot.schema import CreateRequest, uid  # noqa: E402

OFFLINE = "offline-only"
DEMO_PATH = "src/semver/version.py"


def now():
    return datetime.now(timezone.utc).isoformat()


def smoke_reply(arm, number):
    # A harmless two-turn edit. This path never accesses DeepSeek or produces a scored result.
    require(number in (0, 1), "Unexpected preflight step")
    if arm == "mini":
        name = "bash"
        command = f"sed -i 's/^import re$/import re  # offline/' {DEMO_PATH}"
        arguments = {"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" if number else command}
    elif number:
        name = "propose_patch"
        arguments = {
            "summary": "本地测试修改 src/semver/version.py:3 的注释。",
            "changes": [
                {
                    "operation": "replace",
                    "file": DEMO_PATH,
                    "old_text": "import re",
                    "new_text": "import re  # offline",
                }
            ],
        }
    else:
        name = "read_file"
        arguments = {"file": DEMO_PATH, "start_line": 1, "end_line": 8}
    tool = dict(
        id=f"call_{number}", type="function", function=dict(name=name, arguments=json.dumps(arguments))
    )
    content = dict(role="assistant", content="Offline", tool_calls=[tool])
    return httpx.Response(
        200,
        json=dict(
            id="local",
            object="chat.completion",
            created=1,
            model=MODEL,
            choices=[dict(index=0, message=content, finish_reason="tool_calls")],
            usage=dict(
                prompt_tokens=3, completion_tokens=2, prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=3
            ),
        ),
    )


class ArmMeter(Meter):
    """One sequential request stream per system. Never retry an ambiguous payment."""

    inspect_tools = True

    def __init__(self, arm, key, budget, holiday, save):
        super().__init__("peak", budget, max_requests=80, send=self.forward)
        self.key = key
        self.arm = arm
        self.holiday = holiday
        self.save = save
        self.first = 0
        self.goal = ""

    def forward(self, request):
        if self.key == OFFLINE:
            response = smoke_reply(self.arm, len(self.records))
        else:
            response = self._send(request)
        date = response.headers.get("date")
        self.tariff = tariff(
            parsedate_to_datetime(date) if date else datetime.now(timezone.utc), self.holiday
        )
        return response

    def handle_request(self, request):
        body = json.loads(request.content)
        require(len(self.records) - self.first < LIMIT, "Exceeded per-trial limit")
        require(body["model"] == MODEL and body["max_tokens"] in (480, 3072), "Invalid model parameters")
        body.update(temperature=0)
        if len(self.records) == self.first:
            require(self.goal in body["messages"][1]["content"], "Task mismatch")
            if self.arm == "codepilot":
                require(body["messages"][0]["content"] == AUTO_SYSTEM, "Expected unified prompt")
            else:
                require([t["function"]["name"] for t in body["tools"]] == ["bash"], "Expected native bash")
        if self.arm == "mini":
            body.update(thinking={"type": "disabled"})
        req = httpx.Request(
            "POST",
            DEEPSEEK.url,
            json=body,
            extensions=request.extensions,
            headers={"Authorization": "Bearer " + self.key},
        )
        require(self.key.encode() not in req.content, "Credential in request body")
        result = super().handle_request(req)
        record = self.records[-1]
        record.update(tariff=self.tariff, request_sha256=digest(body), max_tokens=body["max_tokens"])
        if self.arm == "mini":
            result.read()
            calls = result.json()["choices"][0]["message"].get("tool_calls") or []
            record["returned_tools"] = [
                "bash" if item.get("function", {}).get("name") == "bash" else "other" for item in calls
            ]
        self.save()
        return result


def mini(folder, checkout, work, base, meter):
    token = secrets.token_hex(32)

    class Bridge(BaseHTTPRequestHandler):
        """Ephemeral authenticated loopback endpoint, one upstream process only."""

        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer " + token:
                self.send_error(403)
                return
            try:
                size = int(self.headers["Content-Length"])
                require(0 < size < 1024**2, "Invalid payload")
                req = httpx.Request(
                    "POST",
                    DEEPSEEK.url,
                    content=self.rfile.read(size),
                    extensions={"timeout": dict(connect=15, read=115, write=30, pool=15)},
                )
                result = meter.handle_request(req)
                data = result.read()
            except Exception as exc:
                meter.failure = meter.failure or type(exc).__name__
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    python = checkout / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    destination = folder / "mini.json"
    allowed_env = {
        "PATH",
        "SYSTEMROOT",
        "COMSPEC",
        "WINDIR",
        "PATHEXT",
        "TMP",
        "TEMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "HOME",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "HOMEDRIVE",
        "HOMEPATH",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed_env}
    env.update(
        MSWEA_SILENT_STARTUP="1",
        MSWEA_GLOBAL_CONFIG_DIR=str(folder / "config"),
        MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT="1",
        PYTHON_DOTENV_DISABLED="1",
        NO_PROXY="127.0.0.1",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        LITELLM_TELEMETRY="False",
        LITELLM_LOG="ERROR",
    )
    with HTTPServer(("127.0.0.1", 0), Bridge) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            job = dict(
                checkout=str(checkout),
                port=server.server_port,
                token=token,
                goal=meter.goal,
                hashes={p: digest(raw) for p, raw in base.items()},
            )
            proc = subprocess.run(
                [str(python), "-I", "-B", "-X", "utf8", str(HERE / "oss_mini.py"), str(destination)],
                input=json.dumps(job).encode() + b"\n" + payload(work, base),
                cwd=folder,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1300,
            )
        finally:
            server.shutdown()
            thread.join()
    require(proc.returncode == 0, f"Upstream interpreter stopped {proc.returncode}")
    result = json.loads(destination.read_text("utf8"))
    if "error" in result:
        raise RuntimeError((meter.failure, result["error"], result["frames"]))
    require(result["steps"] == len(meter.records) - meter.first, "Unmetered query")
    require(
        result["template"] == digest((checkout / "src/minisweagent/config/mini.yaml").read_bytes()),
        "Prompt template changed",
    )
    edits = {
        p: base64.b64decode(v, validate=True) if v is not None else None for p, v in result["changes"].items()
    }
    return result["exit"], edits


def codepilot(folder, base, meter):
    project = folder / "project"
    for name, data in base.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    app = create_app(db_path=folder / "bench.sqlite3", key=meter.key, transport=meter)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        app.state.search_index.vectors.model_dir = folder / "absent"
        require(client.get("/api/bootstrap").json()["unified_tasks"], "Unified entry unavailable")
        workspace = client.post("/api/workspaces", json={"path": str(project.resolve())})
        request = CreateRequest(
            goal=meter.goal,
            workspace_id=workspace.raise_for_status().json()["id"],
            request_id=uid(),
            provider=DEEPSEEK.id,
            model=MODEL,
            max_calls=LIMIT,
            intent="auto",
            consent=True,
            allow_project=True,
        )
        created = client.post("/api/runs", json=request.model_dump(mode="json")).raise_for_status().json()
        run = wait(app.state.store, created["id"], 1250)
        require(not meter.failure, meter.failure)
        require(run.intent == "auto", "User intent changed")
        edits = {}
        if run.patch:
            files = app.state.store.review_patch(run.id, app.state.catalog.secrets)["files"]
            edits = {f["path"]: f["after"].encode() if f["kind"] == "modified" else None for f in files}
        require(
            base
            == {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()},
            "Unexpected live edit",
        )
        return run.exit_status or run.status, edits


def check_versions(checkout):
    require(git(checkout, "rev-parse", "HEAD").decode().strip() == SPEC["mini"], "Wrong upstream revision")
    require(not git(checkout, "status", "--porcelain", "--", "src"), "Modified mini-SWE-agent")
    require(
        not git(ROOT, "diff", "--name-only", SPEC["codepilot"], "--", "backend/codepilot", "backend/vendor"),
        "CodePilot production code differs from the frozen version",
    )
    require(
        not git(ROOT, "ls-files", "-o", "--exclude-standard", "--", "backend/codepilot", "backend/vendor"),
        "Unexpected files under the tested implementation",
    )
    require(set(SPEC["order"]) == set(CASES) and len(SPEC["order"]) == len(CASES) == 10, "Wrong case order")


def smoke(work, checkout):
    base, _, _ = fixtures(work, CASES["S3"])
    for arm in ARMS:
        folder = work / ("smoke-" + arm + "-" + secrets.token_hex(4))
        folder.mkdir()
        meter = ArmMeter(arm, OFFLINE, Decimal(1), False, lambda: None)
        meter.goal = SPEC["template"] + CASES["S3"]["issue"]
        if arm == "mini":
            status, changes = mini(folder, checkout, work, base, meter)
        else:
            status, changes = codepilot(folder, base, meter)
        print("Offline", arm, status, len(meter.records), list(changes), flush=True)
        require(status in ("Submitted", "Proposed") and len(meter.records) == 2, "Preflight failed")
        require(
            changes == {DEMO_PATH: base[DEMO_PATH].replace(b"import re\n", b"import re  # offline\n", 1)},
            "Patch collection failed",
        )


def lock(work, checkout, budget, holiday):
    require(Decimal(0) < budget <= 1, "Use a limit of at most 1 CNY per arm")
    check_versions(checkout)
    controls = {}
    for label, case in CASES.items():
        control = json.loads((work / f"{label}-control.json").read_text("utf8"))
        verify_tree(work, case, control)
        controls[label] = control
    cfg = protocol(controls, holiday, budget)
    data = dict(locked_at=now(), protocol=cfg, protocol_sha256=digest(cfg), controls=controls, rows=[])
    with (work / "locked.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    print("Frozen", data["protocol_sha256"])


def trial(work, checkout, label, arm, meter, control):
    started = time.monotonic()
    case = CASES[label]
    base, _ = verify_tree(work, case, control)
    folder = work / (label + "-" + arm)
    folder.mkdir()
    meter.goal = goal(label)
    meter.first = len(meter.records)
    if arm == "mini":
        status, changes = mini(folder, checkout, work, base, meter)
    else:
        status, changes = codepilot(folder, base, meter)
    require(not meter.failure, meter.failure)
    calls = meter.records[meter.first :]
    require(0 < len(calls) <= LIMIT, "Incomplete trial")
    require(
        isinstance(status, str) and len(status) <= 72 and not sensitive(status, meter.key), "Invalid exit"
    )
    changed = {p: v for p, v in changes.items() if v is not None and allowed(case, base, p) and v != base[p]}
    out_of_scope = sum(v is None or not allowed(case, base, p) for p, v in changes.items())
    require(
        not any(sensitive(raw.decode(), meter.key) for raw in changed.values()), "Unexpected sensitive data"
    )
    delta = encode(base, changed)
    require(changed == decode(case, base, delta), "Could not replay edit")
    return dict(
        id=label,
        arm=arm,
        task_sha256=digest(meter.goal.encode()),
        snapshot=tree_id(base),
        elapsed_ms=round(1000 * (time.monotonic() - started)),
        exit=status,
        calls=calls,
        out_of_scope=out_of_scope,
        patch=delta,
        patch_sha256=digest(delta),
        candidate_sha256=tree_id(changed),
    )


def api_key():
    key = os.environ.get(DEEPSEEK.env, "").strip()
    require(len(key) > 16 and key != OFFLINE, "Set DEEPSEEK_API_KEY")
    return key


def live(work, checkout, fingerprint):
    check_versions(checkout)
    data = json.loads((work / "locked.json").read_text("utf8"))
    cfg = data["protocol"]
    budget = Decimal(cfg["ceiling_each"])
    require(Decimal(0) < budget <= 1, "Invalid cap")
    require(fingerprint == data["protocol_sha256"] == digest(cfg) and not data["rows"], "Unconfirmed lock")
    require(cfg == protocol(data["controls"], cfg["holiday"], budget), "Changed benchmark")
    key = api_key()
    initial = balance(key)
    require(initial >= 2 * budget, "Insufficient funds")
    # Exclusive receipt prevents accidentally reissuing any paid action.
    with (work / "private-balance").open("x", encoding="ascii") as stream:
        stream.write(str(initial))
    data["started_at"] = now()

    def save():
        write_json(work / "requests.json", {arm: m.records for arm, m in meters.items()})

    meters = {arm: ArmMeter(arm, key, budget, cfg["holiday"], save) for arm in ARMS}
    for label, arm in schedule():
        print("Starting", label, arm, flush=True)
        row = trial(work, checkout, label, arm, meters[arm], data["controls"][label])
        data["rows"].append(row)
        write_json(work / "checkpoint.json", data)
        print(
            label,
            arm,
            row["exit"],
            len(row["calls"]),
            len(row["patch"]),
            "edits",
            money(sum(fee(c, c["tariff"]) for c in row["calls"])),
            flush=True,
        )
    data["finished_at"] = now()
    audit(data, scored=False)
    write_json(work / "trials.json", data)
    print("All 20 attempts recorded. Run score and reconcile.", flush=True)


def reconcile(work):
    data = json.loads((work / "scored.json").read_text("utf8"))
    audit(data)
    initial = Decimal((work / "private-balance").read_text("ascii"))
    delta = initial - balance(api_key())
    usage = sum(Decimal(row["cost_cny"]) for row in data["summary"].values())
    result = dict(
        at=now(),
        usage_cny=str(usage),
        balance_delta_cny=str(delta),
        within_one_fen=abs(delta - usage) <= Decimal("0.01"),
    )
    data["settlement"] = result
    audit(data)
    write_json(work / "report.json", data)
    print(json.dumps(result))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["smoke", "lock", "live", "reconcile"])
    cli.add_argument("work", type=Path)
    cli.add_argument("--checkout", type=Path, default=ROOT.parent / "mini-swe-agent")
    cli.add_argument("--budget-each", type=Decimal, default=Decimal("1"))
    cli.add_argument("--holiday", action="store_true", help="Mainland China public holiday, off-peak all day")
    cli.add_argument("--confirm-sha256", help="Required for paid requests, printed by lock")
    args = cli.parse_args()
    work, checkout = args.work.resolve(), args.checkout.resolve()
    if args.action == "smoke":
        check_versions(checkout)
        smoke(work, checkout)
    elif args.action == "lock":
        lock(work, checkout, args.budget_each, args.holiday)
    elif args.action == "live":
        live(work, checkout, args.confirm_sha256)
    else:
        reconcile(work)


if __name__ == "__main__":
    main()

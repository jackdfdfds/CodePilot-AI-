"""Offline V5 control experiment or isolated, interactive two-patch demo.

The fixtures are data. Only the verifier's disposable containers import the
generated Python modules. The host never imports or evaluates fixture text.
"""

import argparse
import hashlib
import json
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from codepilot import ROOT, VERSION  # noqa: E402
from codepilot.patches import EditProject  # noqa: E402
from codepilot.schema import CreateRequest, PatchDecision, uid  # noqa: E402
from codepilot.store import Store  # noqa: E402

CASES = HERE / "repairs.json"
VARIANTS = {"partial": "方案 A", "correct": "方案 B"}
MODULE = "solution.py"


def sources(case):
    signature = case["signature"]
    name = signature.split("(")[0]

    def tests(*keys):
        body = f"import unittest\nfrom solution import {name}\n\nclass Checks(unittest.TestCase):\n"
        for key in keys:
            inputs, expected = case[key]
            body += f"    def test_{key}(self):\n        self.assertEqual({name}({inputs}), {expected!r})\n"
        return body

    return {
        MODULE: f"def {signature}:\n    return {case['original']}\n",
        "test_solution.py": tests("failure", "guard"),
        "acceptance/test_edge.py": tests("acceptance"),
    }


def propose(store, root, case, variant):
    original = sources(case)
    root.mkdir()
    for rel, text in original.items():
        target = root / rel
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(text.encode())
    workspace = store.register(root)
    project = EditProject(root, workspace.name, ())
    project.observe(project.plan("read_file", {"file": MODULE}))
    change = dict(
        operation="replace",
        file=MODULE,
        old_text="return " + case["original"],
        new_text="return " + case[variant],
    )
    project.plan("propose_patch", {"summary": case["goal"], "changes": [change]})
    req = CreateRequest(
        goal=f"{VARIANTS[variant]} · {case['goal']}",
        workspace_id=workspace.id,
        request_id=uid(),
        intent="edit",
        provider="offline",
        consent=True,
        allow_project=True,
    )
    created, _ = store.create(req, "离线预设补丁", workspace.name)
    with store.update(created.id, "patch.proposed", patch=project.patch) as run:
        run.status, run.exit_status = "completed", "Proposed"
        run.patch = project.patch.info()
        run.answer = (
            "这是 V5 验证演示，使用独立的示例项目。点击下方的**待审查**卡片，"
            "展开**验证补丁**并选择**开始验证**。\n\n"
            "对比两种方案的普通用例和独立验收结果。只有点**应用修改**才会写入这份示例。"
        )
    return run


def measure(store, root, case, variant):
    proposal = propose(store, root, case, variant)
    store.verify_patch(proposal.id, proposal.revision, ())
    end = time.monotonic() + 120
    while store.active():
        if time.monotonic() > end:
            raise TimeoutError(case["id"])
        time.sleep(0.05)
    run = store.get(proposal.id)
    result = run.verification
    expected = "passed" if variant == "correct" else "failed"
    if result.status != expected:
        raise RuntimeError(f"{case['id']}/{variant}: {result.status} {result.message}")
    if (
        run.patch.status != "pending"
        or result.before.total != 3
        or result.before.failed == 0
        or result.after.acceptance != 1
        or result.after.failed != int(variant == "partial")
    ):
        raise RuntimeError("Unexpected test inventory or patch state")
    original = sources(case)

    def unchanged():
        data = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        if data != {k: v.encode() for k, v in original.items()}:
            raise RuntimeError("Verification or undo changed the fixture")

    unchanged()
    if variant == "correct":
        # Only the benchmark approves writes, exclusively to disposable fixtures.
        applied = store.decide_patch(run.id, PatchDecision(action="apply", revision=run.revision), ())
        wanted = original[MODULE].replace("return " + case["original"], "return " + case["correct"])
        if (root / MODULE).read_bytes() != wanted.encode():
            raise RuntimeError("Wrong bytes applied")
        store.decide_patch(run.id, PatchDecision(action="revert", revision=applied.revision), ())
    else:
        store.decide_patch(run.id, PatchDecision(action="discard", revision=run.revision), ())
    unchanged()
    print(case["id"], variant, result.status, result.elapsed_ms, "ms", file=sys.stderr, flush=True)
    return result


def experiment(data, base):
    results = []
    image = None
    with (
        tempfile.TemporaryDirectory(dir=base) as tmp,
        closing(Store(Path(tmp) / "bench.sqlite3", lambda: None)) as store,
    ):
        for i, case in enumerate(json.loads(data)):
            pair = {}
            for variant in VARIANTS:
                report = measure(store, Path(tmp) / f"fixture-{i}-{variant}", case, variant)
                if image is not None and report.image != image:
                    raise RuntimeError("Image changed during the experiment")
                image = report.image
                pair[variant] = report.model_dump(exclude={"snapshot", "started_at", "image", "message"})
            if pair["partial"]["before"] != pair["correct"]["before"]:
                raise RuntimeError("Inconsistent baseline")
            results.append({"id": case["id"], **pair})
    return dict(
        version=VERSION,
        mode="offline-presets",
        fixture_sha256=hashlib.sha256(data).hexdigest(),
        image=image,
        results=results,
    )


def serve(port, dist, base, case):
    import uvicorn
    from codepilot.app import create_app

    if not (dist / "index.html").is_file():
        raise FileNotFoundError("Build the workbench frontend first.")
    # Keep each launch separate, including when the user applies a sample patch.
    folder = Path(tempfile.mkdtemp(prefix="v5-demo-", dir=base))
    db = folder / "demo.sqlite3"
    with closing(Store(db, lambda: None)) as store:
        for variant in VARIANTS:
            run = propose(store, folder / ("range-" + variant), case, variant)
            print(f"{variant}  http://127.0.0.1:{port}/?run={run.id}", flush=True)
    app = create_app(db_path=db, offline=True, static_path=dist)
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true", help="Verify both proposals per fixture with Docker")
    mode.add_argument("--serve", type=int, metavar="PORT", help="Serve two interactive offline workspaces")
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend" / "dist")
    parser.add_argument("--output", type=Path, help="Save the benchmark to a new JSON file")
    args = parser.parse_args()
    base = ROOT / ".state"
    base.mkdir(exist_ok=True)
    data = CASES.read_bytes().replace(b"\r\n", b"\n")
    if args.serve is not None:
        serve(args.serve, args.dist.resolve(), base, json.loads(data)[0])
        return
    report = json.dumps(experiment(data, base), ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8") as file:
            print(report, file=file)
    else:
        print(report)


if __name__ == "__main__":
    main()

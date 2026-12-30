"""V5: separate a patch proposal, test evidence and the decision to publish."""

import json
import os
import sqlite3
import subprocess
import time
from functools import partial
from threading import Event

import pytest
from codepilot import verification as check
from codepilot.patches import EditProject
from codepilot.schema import Verification
from codepilot.tools import ToolHint
from conftest import local_client
from test_patches import ORIGINAL, SOURCE, decision, files, prepare, propose, submit

PUBLIC = "test_ranges.py"
PRIVATE = "acceptance/test_bounds.py"
BODY = """from range_parser import parse_ranges
import unittest
class Ranges(unittest.TestCase):
    def test_right(self):
        self.assertEqual(parse_ranges(1,3), [1,2,3])
    def test_empty(self):
        self.assertEqual(parse_ranges(5,2), [])
"""
HOLDOUT = """from range_parser import parse_ranges
import os
import unittest
from pathlib import Path
class Independent(unittest.TestCase):
    def test_point(self):
        self.assertEqual(parse_ranges(5,5), [5])
    def test_isolation(self):
        self.assertNotEqual(os.getuid(), 0)
        self.assertFalse(os.getenv("OPENAI_API_KEY"))
        self.assertFalse(Path(".env").exists())
        self.assertEqual(os.listdir("/sys/class/net"), ["lo"])
        self.assertFalse(Path("/var/run/docker.sock").exists())
        self.assertFalse(os.access(__file__, os.W_OK))
        self.assertFalse(os.access("range_parser.py", os.W_OK))
"""


def sample(client):
    root = prepare(client)
    (root / PUBLIC).write_text(BODY, encoding="utf-8")
    (root / "acceptance").mkdir()
    (root / PRIVATE).write_text(HOLDOUT, encoding="utf-8")
    (root / ".env").write_text("ignored", encoding="utf-8")
    return root


def start(client, url, run, **opts):
    return client.post(url + "/patch/verify", json={"revision": run["revision"], "consent": True, **opts})


def finish(client, url, timeout=5):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        r = client.get(url).raise_for_status().json()
        if r["verification"]["status"] != "running":
            return r
        time.sleep(0.05)
    pytest.fail("Verification did not finish")


def simulated(monkeypatch, execute):
    monkeypatch.setattr(check, "docker_cli", lambda _: (["fixture"], "sha256:" + "a" * 64))
    monkeypatch.setattr(check, "run_suite", execute)


def test_verify_is_explicit_locked_versioned_and_persisted(db, monkeypatch):
    entered, resume = Event(), Event()
    seen = []

    def execute(cli, image, folder, data, tests, secrets):
        seen.append(data)
        entered.set()
        assert resume.wait(5)
        assert sorted(tests) == [PRIVATE, PUBLIC]
        assert sorted(data) == sorted([SOURCE, PUBLIC, PRIVATE])
        return {
            (PUBLIC, "R.test_one"): "pass",
            (PRIVATE, "I.test_point"): "fail" if len(seen) == 1 else "pass",
        }

    simulated(monkeypatch, execute)
    with local_client(db) as client:
        root = sample(client)
        original = files(root)
        url, run = submit(client)
        assert not run["verification"] and not seen
        assert start(client, url, run, consent=False).status_code == 422
        assert start(client, url, run, consent=1).status_code == 422
        assert start(client, url, run, command="ls").status_code == 422
        assert start(client, url, run, revision=run["revision"] - 1).status_code == 409
        response = start(client, url, run)
        assert response.status_code == 202 and response.json()["verification"]["status"] == "running"
        assert entered.wait(4)
        active = client.get(url).json()
        assert active["status"] == "completed" and active["patch"]["status"] == "pending"
        assert start(client, url, active).status_code == 409
        for action in ("apply", "discard"):
            assert decision(client, url, active, action).status_code == 409
        assert client.delete("/api/conversations/" + run["id"]).status_code == 409
        resume.set()
        done = finish(client, url)
        result = done["verification"]
        assert result["status"] == "passed" and result["fixed"] == 1 and result["regressions"] == 0
        assert result["frozen_changes"] == 1 and result["after"]["acceptance_passed"] == 1
        assert seen[0][PUBLIC] == seen[1][PUBLIC] and seen[0][SOURCE] != seen[1][SOURCE]
        assert files(root) == original
        assert decision(client, url, run, "apply").status_code == 409
        kinds = [e["kind"] for e in client.get(url + "/events").json()]
        assert kinds[-4:] == [
            "verification.started",
            "verification.progress",
            "verification.progress",
            "verification.passed",
        ]
    with local_client(db) as client:
        assert client.get(url).json() == done
        applied = decision(client, url, done, "apply").raise_for_status().json()
        assert applied["verification"] == result and applied["patch"]["status"] == "applied"
        assert start(client, url, applied).status_code == 409
        reverted = decision(client, url, applied, "revert").raise_for_status().json()
        assert reverted["verification"] == result and files(root) == original


def test_recheck_test_changes_during_and_after_verify(client, monkeypatch):
    root = sample(client)
    url, run = submit(client)

    def execute(cli, image, folder, *_):
        if folder.name == "after":
            (root / PUBLIC).write_text(BODY + "# changed", encoding="utf-8")
        return {(PUBLIC, "T.test_a"): "pass"}

    simulated(monkeypatch, execute)
    start(client, url, run).raise_for_status()
    updated = finish(client, url)
    assert updated["verification"]["status"] == "unverified" and "变化" in updated["verification"]["message"]
    start(client, url, updated).raise_for_status()
    passed = finish(client, url)
    assert passed["verification"]["status"] == "passed" and not passed["verification"]["fixed"]
    (root / PRIVATE).write_text(HOLDOUT + "# updated", encoding="utf-8")
    assert client.get(url + "/patch").json()["verification_stale"]
    assert decision(client, url, passed, "apply").status_code == 409
    assert client.get(url).json()["verification"]["status"] == "unverified"
    assert (root / SOURCE).read_bytes() == ORIGINAL.encode()


@pytest.mark.parametrize(
    "after,expected",
    [
        (["pass", "fail"], "failed"),
        (["fail", "pass"], "failed"),
        (["pass", "skip"], "unverified"),
        (["pass"], "unverified"),
        (["pass", "pass"], "passed"),
    ],
)
def test_verdict_requires_identical_complete_tests(client, monkeypatch, after, expected):
    root = sample(client)
    url, run = submit(client)

    def execute(cli, image, folder, *args):
        states = ["fail", "pass"] if folder.name == "before" else after
        return {(PUBLIC, "T.test_" + str(i)): s for i, s in enumerate(states)}

    simulated(monkeypatch, execute)
    start(client, url, run).raise_for_status()
    result = finish(client, url)["verification"]
    assert result["status"] == expected
    if after == ["pass", "fail"]:
        assert result["fixed"] == result["regressions"] == 1 and result["failures"] == [
            PUBLIC + " · T.test_1"
        ]
    assert (root / SOURCE).read_bytes() == ORIGINAL.encode()


def test_no_tests_no_docker_or_host_fallback_and_no_model_override(client, monkeypatch):
    prepare(client)
    url, run = submit(client)
    monkeypatch.setattr(check, "docker_cli", lambda _: pytest.fail("no tests"))
    start(client, url, run).raise_for_status()
    done = finish(client, url)
    assert done["verification"]["status"] == "unverified" and "未找到" in done["verification"]["message"]
    assert decision(client, url, done, "discard").is_success
    assert start(client, url, client.get(url).json()).status_code == 409


def test_selection_sensitive_data_and_conflict_checks(client, monkeypatch):
    root = sample(client)
    (root / "keys.py").write_text('password = "fake-custom-value"', encoding="utf-8")
    url, run = submit(
        client, multiple=False, selected_files=[SOURCE, PUBLIC], allow_project=False, allow_selected=True
    )

    def execute(cli, image, folder, data, tests, secrets):
        assert sorted(data) == [SOURCE, PUBLIC] and tests == [PUBLIC]
        return {(PUBLIC, "T.test_one"): "pass"}

    simulated(monkeypatch, execute)
    start(client, url, run).raise_for_status()
    active = finish(client, url)
    assert active["verification"]["status"] == "passed"
    (root / SOURCE).write_text("modified", encoding="utf-8")
    assert start(client, url, active).status_code == 409
    (root / SOURCE).write_bytes(ORIGINAL.encode())
    url, run = submit(client)
    start(client, url, run).raise_for_status()
    state = finish(client, url)
    assert state["verification"]["status"] == "unverified" and "fake-custom-value" not in str(state)


@pytest.mark.parametrize(
    "error", [FileNotFoundError("secret dir"), subprocess.TimeoutExpired("private path", 20)]
)
def test_environment_failure_never_publishes_logs_or_a_pass(client, monkeypatch, error):
    sample(client)
    url, run = submit(client)

    def broken(*args):
        raise error

    simulated(monkeypatch, broken)
    start(client, url, run).raise_for_status()
    done = finish(client, url)
    assert done["verification"]["status"] == "unverified"
    assert "secret dir" not in str(done) and "private path" not in str(done)
    assert decision(client, url, done, "discard").is_success


def test_forged_malformed_outputs_and_protected_tests(project):
    record = [PUBLIC, "R.test_me", "pass"]
    for payload in [
        [],
        [record, record],
        [[PUBLIC, "other", "pass"]],
        [[PRIVATE, "R.test_me", "pass"]],
        [[PUBLIC, "R.test_me", "ok"]],
        [[PUBLIC, "R.test_sensitive", "pass"]],
    ]:
        with pytest.raises(check.NotVerified):
            check.parse_results(json.dumps(payload).encode(), [PUBLIC], ("sensitive",))
    with pytest.raises(check.NotVerified):
        check.parse_results(b" " * (check.MAX_RESULTS + 1), [PUBLIC], ())
    edit = EditProject(project.root, "source", "")
    for path in (PRIVATE, "pkg/Acceptance/test_other.py"):
        with pytest.raises(ToolHint, match="独立验收"):
            propose(edit, {"operation": "add", "file": path, "new_text": "pass"})


def test_interrupted_verification_is_not_replayed(db):
    with local_client(db) as client:
        sample(client)
        url, run = submit(client)
        store = client.app.state.store
        with store.changed:
            r = store.get(run["id"])
            r.verification = Verification()
            store._save(r, "verification.started")
    with local_client(db) as client:
        done = client.get(url).json()
        assert done["verification"]["status"] == "unverified"
        assert done["patch"]["status"] == "pending" and "退出" in done["verification"]["message"]


def test_cli_environment_drops_host_settings_and_keys(monkeypatch):
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    monkeypatch.setenv("HTTP_PROXY", "proxy")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    env = check.DockerEnvironment.cli_env()
    assert not {"DOCKER_CONTEXT", "HTTP_PROXY", "OPENAI_API_KEY"}.intersection(env)


def test_failed_report_commit_never_exposes_pass_or_blocks_recheck(client, monkeypatch):
    sample(client)
    url, run = submit(client)
    simulated(monkeypatch, lambda *_: {(PUBLIC, "Ranges.test_right"): "pass"})
    store = client.app.state.store
    save = store._save

    def fail_once(r, kind, **opts):
        if kind == "verification.passed":
            monkeypatch.setattr(store, "_save", save)
            raise sqlite3.OperationalError("private message")
        save(r, kind, **opts)

    monkeypatch.setattr(store, "_save", fail_once)
    start(client, url, run).raise_for_status()
    done = finish(client, url)
    assert done["verification"]["status"] == "unverified"
    assert "private message" not in str(done)
    start(client, url, done).raise_for_status()
    assert finish(client, url)["verification"]["status"] == "passed"


@pytest.mark.skipif(os.getenv("CODEPILOT_VERIFY_DOCKER") != "1", reason="opt in to local Docker integration")
def test_real_docker_timeout_keeps_patch_and_releases_lock(client, monkeypatch):
    root = sample(client)
    (root / PUBLIC).write_text("import time\ntime.sleep(5)\n" + BODY, encoding="utf-8")
    monkeypatch.setattr(check, "DockerEnvironmentConfig", partial(check.DockerEnvironmentConfig, timeout=1))
    original = files(root)
    url, run = submit(client)
    start(client, url, run).raise_for_status()
    done = finish(client, url, 60)
    assert done["verification"]["status"] == "unverified" and "超时" in done["verification"]["message"]
    assert done["patch"]["status"] == "pending" and files(root) == original
    assert decision(client, url, done, "discard").is_success


@pytest.mark.skipif(os.getenv("CODEPILOT_VERIFY_DOCKER") != "1", reason="opt in to local Docker integration")
def test_real_docker_verdict_isolation_and_no_writes(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only-value")
    root = sample(client)
    original = files(root)
    url, run = submit(client)
    start(client, url, run).raise_for_status()
    passed = finish(client, url, 90)
    report = passed["verification"]
    assert report["status"] == "passed", report
    assert report["fixed"] == 2 and report["after"]["passed"] == 4
    assert report["after"]["acceptance_passed"] == 2 and files(root) == original
    # Same original, public and independent tests. The second candidate handles
    # non-empty ranges but forgets the single-element case.
    stage = EditProject._stage

    def partial_repair(self, edits):
        fix = next(e for e in edits if e.file == SOURCE)
        fix.new_text = fix.new_text.replace("end + 1", "end + (start < end)")
        return stage(self, edits)

    monkeypatch.setattr(EditProject, "_stage", partial_repair)
    url, wrong = submit(client)
    start(client, url, wrong).raise_for_status()
    failed = finish(client, url, 90)
    assert failed["verification"]["status"] == "failed" and failed["verification"]["after"]["failed"] == 1
    assert failed["verification"]["before"] == report["before"]
    assert failed["verification"]["failures"] == [PRIVATE + " · Independent.test_point"]
    assert failed["patch"]["status"] == "pending" and files(root) == original

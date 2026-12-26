"""V2 review lifecycle; no provider, user repository or shell is needed."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from codepilot import patch_io
from codepilot.patches import EditProject
from codepilot.schema import ServiceError
from codepilot.tools import TaskFailure, ToolHint
from conftest import await_run, create, local_client, pending_endpoint, request_data
from test_provider import call, reply

ORIGINAL = "\ufeff# local work\r\ndef parse_ranges(start, end):\r\n    result = []\r\n    result.extend(range(start, end))\r\n    return result"
FIXED = ORIGINAL.replace("range(start, end)", "range(start, end + 1)")
ADDED = "tests/test_ranges.py"
SOURCE = "range_parser.py"
OLD = "old_notes.md"


def prepare(client):
    root = client.test_root
    root.mkdir(parents=True, exist_ok=True)
    (root / SOURCE).write_bytes(ORIGINAL.encode())
    (root / OLD).write_bytes(b"")
    (root / "personal.txt").write_bytes(b"my uncommitted work")
    return root


def submit(client, *, multiple=True, **options):
    data = request_data(
        intent="edit", goal="修复区间右端点" + ("，补齐测试" if multiple else ""), allow_project=True
    )
    data.update(options)
    url = create(client, data)
    return url, await_run(client, url, "completed")


def decision(client, url, run, action):
    return client.post(url + "/patch", json={"action": action, "revision": run["revision"]})


def files(root):
    return {f.relative_to(root).as_posix(): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def test_review_roundtrip_reopen_and_undo(db):
    with local_client(db) as client:
        root = prepare(client)
        initial = files(root)
        url, run = submit(client)
        assert files(root) == initial and not (root / "tests").exists()
        assert run["status"] == "completed" and run["intent"] == "edit"
        assert run["exit_status"] == "Proposed"
        assert run["patch"]["files"] == 3 and run["patch"]["status"] == "pending"
        assert run["rounds"][-1]["actions"][0]["tool"] == "propose_patch"
        assert "before" not in run["patch"] and "old_text" not in str(run)
        detail = client.get(url + "/patch").json()
        assert [item["kind"] for item in detail["files"]] == ["modified", "added", "deleted"]
        first, added, removed = detail["files"]
        assert (first["before"], first["after"]) == (ORIGINAL, FIXED)
        assert first["additions"] == first["deletions"] == 1
        assert added["before"] is None and "涉及测试文件" in added["risks"]
        assert removed["after"] is None and removed["before"] == "" and "将删除文件" in removed["risks"]
        assert not any(f["conflict"] for f in detail["files"])
        assert decision(client, url, run, "revert").status_code == 409
        assert (
            client.post(
                url + "/patch", json={"action": "apply", "revision": run["revision"], "files": []}
            ).status_code
            == 422
        )
        assert (
            client.post(url + "/patch", json={"action": "apply", "revision": run["revision"] - 1}).status_code
            == 409
        )
        assert files(root) == initial
    with local_client(db, key="") as client:
        assert client.get(url + "/patch").json() == detail
        applied = decision(client, url, run, "apply").json()
        assert applied["patch"]["status"] == "applied" and applied["revision"] == run["revision"] + 1
        assert (root / SOURCE).read_bytes() == FIXED.encode()
        assert not (root / OLD).exists() and (root / ADDED).read_bytes() == added["after"].encode()
        assert decision(client, url, run, "apply").json() == applied
        assert decision(client, url, run, "discard").status_code == 409
        assert decision(client, url, run, "revert").status_code == 409
        assert not any(f["conflict"] for f in client.get(url + "/patch").json()["files"])
    with local_client(db, key="") as client:
        (root / "personal.txt").write_bytes(b"new work")
        (root / "tests/mine.py").write_bytes(b"# keep me\n")
        reverted = decision(client, url, applied, "revert").json()
        assert reverted["patch"]["status"] == "reverted"
        assert decision(client, url, applied, "revert").json() == reverted
        assert decision(client, url, run, "apply").status_code == 409
        assert files(root) == {**initial, "tests/mine.py": b"# keep me\n", "personal.txt": b"new work"}
        assert client.get(url + "/patch").json()["files"] == detail["files"]
        assert [e["kind"] for e in client.get(url + "/events").json()][-3:] == [
            "patch.proposed",
            "patch.applied",
            "patch.reverted",
        ]
        assert client.get("/api/bootstrap").json()["runs"][0]["patch"]["status"] == "reverted"


def test_discard_never_writes_and_history_follows_conversation(client, monkeypatch):
    root = prepare(client)
    start = files(root)
    url, run = submit(client)
    patch = client.get(url + "/patch").json()
    monkeypatch.setattr("codepilot.store.UNDO_SECONDS", 60)
    result = decision(client, url, run, "discard").json()
    assert result["patch"]["status"] == "discarded"
    assert decision(client, url, run, "discard").json() == result
    assert decision(client, url, run, "apply").status_code == 409
    assert files(root) == start
    response = client.delete("/api/conversations/" + run["id"]).json()
    assert client.get(url + "/patch").status_code == 404
    assert decision(client, url, run, "apply").status_code == 404
    client.post("/api/conversations/restore", json={"token": response["token"]}).raise_for_status()
    assert client.get(url + "/patch").json()["files"] == patch["files"]
    client.delete("/api/conversations/" + run["id"]).raise_for_status()
    store = client.app.state.store
    with store.changed:
        store.db.execute("UPDATE removed_turns SET expires=?", (time.time() - 1,))
        store.purge_removed()
        assert store.db.execute("SELECT count(*) FROM patches").fetchone()[0] == 0
    assert files(root) == start


@pytest.mark.parametrize("target", [SOURCE, ADDED, OLD])
@pytest.mark.parametrize("reverse", [False, True])
def test_whole_batch_stops_if_any_file_changed(client, target, reverse):
    root = prepare(client)
    url, run = submit(client)
    if reverse:
        run = decision(client, url, run, "apply").json()
    path = root / target
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"# unsaved elsewhere\n")
    expected = files(root)
    conflict = decision(client, url, run, "revert" if reverse else "apply")
    assert conflict.status_code == 409 and "重新比较" in conflict.text
    assert files(root) == expected
    assert client.get(url).json() == run
    changed = [f for f in client.get(url + "/patch").json()["files"] if f["conflict"]]
    assert len(changed) == 1 and changed[0]["path"] == target
    assert changed[0]["conflict"]["current"] == "# unsaved elsewhere\n"
    if not reverse:
        decision(client, url, run, "discard").raise_for_status()
        assert files(root) == expected


def test_recheck_content_not_just_metadata_and_no_secret_leaks(client):
    root = prepare(client)
    url, run = submit(client)
    path = root / SOURCE
    modified = path.stat().st_mtime_ns
    path.write_bytes(ORIGINAL.replace("local", "other").encode())
    os.utime(path, ns=(modified, modified))
    assert decision(client, url, run, "apply").status_code == 409
    path.write_bytes(b'password = "do-not-export-these-characters"')
    response = client.get(url + "/patch")
    assert "do-not-export" not in response.text and "current" not in response.json()["files"][0]["conflict"]
    path.write_bytes(ORIGINAL.encode())
    assert client.get(url + "/patch").json()["files"][0]["conflict"] is None
    applied = decision(client, url, run, "apply").json()
    decision(client, url, applied, "revert").raise_for_status()
    assert not (root / "tests").exists()


def test_hardlink_created_during_review_is_never_followed(client):
    root = prepare(client)
    url, run = submit(client)
    os.link(root / SOURCE, root.parent / "elsewhere.py")
    assert client.get(url + "/patch").json()["files"][0]["conflict"]
    assert decision(client, url, run, "apply").status_code == 409
    assert (root.parent / "elsewhere.py").read_bytes() == ORIGINAL.encode()


def test_replaced_project_is_not_a_valid_target(client):
    root = prepare(client)
    url, run = submit(client)
    root.rename(root.parent / "previous")
    prepare(client)
    assert decision(client, url, run, "apply").status_code == 409
    assert (root / SOURCE).read_bytes() == ORIGINAL.encode()


def test_write_failure_rolls_back_earlier_files_and_keeps_review_open(client, monkeypatch):
    root = prepare(client)
    before = files(root)
    url, run = submit(client)
    real = patch_io._install

    def fail(source, target):
        if target.name == "test_ranges.py":
            raise PermissionError
        real(source, target)

    monkeypatch.setattr(patch_io, "_install", fail)
    assert decision(client, url, run, "apply").status_code == 409
    assert files(root) == before and not (root / "tests").exists()
    assert client.get(url).json() == run


def test_duplicate_apply_and_discard_are_serialized(client):
    root = prepare(client)
    url, run = submit(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda a: decision(client, url, run, a), ["apply", "discard"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    final = client.get(url).json()
    assert (root / SOURCE).read_bytes() == (
        FIXED if final["patch"]["status"] == "applied" else ORIGINAL
    ).encode()
    assert final["revision"] == run["revision"] + 1


def test_no_read_no_existing_file_edits(client):
    root = prepare(client)
    url = create(client, request_data(intent="edit", goal="修复区间右端点"))
    run = await_run(client, url)
    assert run["patch"] is None
    client.post(pending_endpoint(url, run), json={"allow": False}).raise_for_status()
    result = await_run(client, url, "completed")
    assert result["patch"] is None and client.get(url + "/patch").status_code == 404
    assert (
        decision(client, url, result, "apply").status_code == 404
        and (root / SOURCE).read_bytes() == ORIGINAL.encode()
    )


def test_patch_is_not_exposed_in_ask_mode_and_cannot_be_injected(db):
    def provider(req):
        data = json.loads(req.content)
        assert "propose_patch" not in str(data["tools"])
        return reply(
            calls=[
                call(
                    1,
                    "propose_patch",
                    summary="x",
                    changes=[{"file": "extra.py", "operation": "add", "new_text": "pass"}],
                )
            ]
        )

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        url = create(client, request_data())
        assert "工具调用范围" in await_run(client, url, "failed")["error"]
        assert client.get(url + "/patch").status_code == 404
        assert not (client.test_root / "extra.py").exists()


def test_github_snapshot_cannot_be_modified_and_request_intent_is_immutable(client):
    root = prepare(client)
    space = client.app.state.store.register(root, source="https://github.com/sample/project")
    req = request_data(intent="edit", workspace_id=space.id)
    assert client.post("/api/runs", json=req).status_code == 422
    req["intent"] = "ask"
    req["goal"] = "直接回答"
    await_run(client, create(client, req), "completed")
    local = client.test_root.parent / "other"
    local.mkdir()
    (local / "main.py").write_bytes(b"pass")
    req = request_data(goal="直接回答", workspace_id=client.app.state.store.register(local).id)
    await_run(client, create(client, req), "completed")
    assert client.post("/api/runs", json={**req, "intent": "edit"}).status_code == 409


def test_stop_with_inflight_patch_cannot_save_or_write(db):
    started, release = Event(), Event()

    def provider(req):
        started.set()
        release.wait(3)
        return reply(
            calls=[
                call(
                    1,
                    "propose_patch",
                    summary="x",
                    changes=[{"file": "extra.py", "operation": "add", "new_text": "pass"}],
                )
            ]
        )

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        url = create(client, request_data(intent="edit"))
        assert started.wait(2)
        client.post(url + "/cancel", json={}).raise_for_status()
        release.set()
        assert client.get(url).json()["status"] == "cancelled"
        assert client.get(url + "/patch").status_code == 404
        assert not (client.test_root / "extra.py").exists()


def test_recoverable_patch_problem_can_be_corrected_on_the_last_call(db):
    calls = []

    def provider(req):
        data = json.loads(req.content)
        calls.append(data)
        if len(calls) == 1:
            return reply(calls=[call(1, "read_file", file=SOURCE)])
        old = "range(a,b)" if len(calls) == 2 else "range(start, end)"
        return reply(
            calls=[
                call(
                    len(calls),
                    "propose_patch",
                    summary="修改右边界",
                    changes=[
                        {
                            "operation": "replace",
                            "file": SOURCE,
                            "old_text": old,
                            "new_text": "range(start, end + 1)",
                        }
                    ],
                )
            ]
        )

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        root = prepare(client)
        url, run = submit(client, max_calls=3)
        assert len(calls) == 3
        assert [t["function"]["name"] for t in calls[-1]["tools"]] == ["propose_patch"]
        assert run["rounds"][1]["actions"][0]["status"] == "failed"
        assert run["patch"]["files"] == 1 and client.get(url + "/patch").json()["files"][0]["after"] == FIXED
        assert (root / SOURCE).read_bytes() == ORIGINAL.encode()


def propose(project, *edits):
    project.plan("propose_patch", {"summary": "修改", "changes": list(edits)})
    return project.patch


@pytest.mark.parametrize(
    "path",
    [
        "../out.py",
        "/tmp/x.py",
        "C:/foo.py",
        "src\\file.py",
        ".git/hooks/action.py",
        "private_key.txt",
        "foo:bar.py",
        "x//y.py",
        "x/./y.py",
        "NUL.py",
        "con .txt",
        "node_modules/thing.ts",
        "x.exe",
        "password.json",
        "bad\u202ename.py",
        ".. /b.txt",
    ],
)
def test_added_paths_are_restricted(project, path):
    edit = EditProject(project.root, "source", "")
    with pytest.raises(TaskFailure):
        propose(edit, {"operation": "add", "file": path, "new_text": "x"})
    assert not edit.patch


def test_selection_and_read_ranges_apply_to_edits_and_deletions(project):
    folder = project.root / "pkg"
    folder.mkdir()
    (folder / "foo.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    edit = EditProject(project.root, "source", "", selected=["pkg/"])
    edit.observe(edit.plan("read_file", {"file": "pkg/foo.py", "end_line": 1}))
    change = {"operation": "replace", "file": "pkg/foo.py", "old_text": "two", "new_text": "TWO"}
    with pytest.raises(ToolHint, match="完整读取"):
        propose(edit, change)
    with pytest.raises(ToolHint, match="完整读取"):
        propose(edit, {"operation": "delete", "file": "pkg/foo.py"})
    with pytest.raises(TaskFailure, match="授权范围"):
        propose(edit, {"operation": "add", "file": "pkg-other/test.py", "new_text": "pass"})
    edit.observe(edit.plan("read_file", {"file": "pkg/foo.py", "start_line": 2}))
    with pytest.raises(ToolHint, match="重叠"):
        propose(edit, change, change)
    with pytest.raises(ToolHint, match="唯一"):
        propose(edit, {**change, "old_text": "e"})
    with pytest.raises(TaskFailure, match="凭证"):
        propose(edit, {**change, "new_text": 'password = "not-a-real-password"'})
    edit.exclude("pkg/foo.py")
    with pytest.raises(TaskFailure, match="授权范围"):
        propose(edit, change)
    assert edit.patch is None


def test_multiple_replacements_keep_bom_crlf_and_unrelated_edits(project):
    path = project.root / SOURCE
    body = "\ufeff# previously changed\r\none\r\ntwo\r\nthree\nfour"
    path.write_bytes(body.encode())
    edit = EditProject(project.root, "source", "", selected=[SOURCE])
    edit.observe(edit.plan("read_file", {"file": SOURCE}))
    change = {"operation": "replace", "file": SOURCE, "old_text": "one\ntwo", "new_text": "eins\nzwei"}
    patch = propose(edit, change, {**change, "old_text": "four", "new_text": "vier"})
    assert patch.files[0].after == "\ufeff# previously changed\r\neins\r\nzwei\r\nthree\nvier"
    assert path.read_bytes() == body.encode()


@pytest.mark.parametrize("action", ["apply", "revert", "discard"])
def test_sqlite_failure_leaves_the_batch_and_the_decision_unchanged(client, action):
    root = prepare(client)
    url, run = submit(client)
    if action == "revert":
        run = decision(client, url, run, "apply").raise_for_status().json()
    before = files(root)
    prior = client.get(url + "/patch").json()
    store = client.app.state.store
    with store.changed, store.db:
        store.db.execute("""CREATE TRIGGER fail_history BEFORE INSERT ON events
            BEGIN SELECT RAISE(ABORT, 'history unavailable'); END""")
    failure = decision(client, url, run, action)
    assert failure.status_code == 409 and "无法保存变更记录" in failure.text
    assert client.get(url).json() == run
    assert client.get(url + "/patch").json() == prior
    assert files(root) == before
    with store.changed, store.db:
        store.db.execute("DROP TRIGGER fail_history")
    decision(client, url, run, action).raise_for_status()


def test_socket_shutdown_after_commit_does_not_undo_the_files(client, monkeypatch):
    root = prepare(client)
    url, run = submit(client)

    def closed():
        raise RuntimeError("Event loop is closed")

    monkeypatch.setattr(client.app.state.store, "_publish", closed)
    result = decision(client, url, run, "apply").raise_for_status().json()
    assert client.get(url).json() == result and result["patch"]["status"] == "applied"
    assert (root / SOURCE).read_bytes() == FIXED.encode()
    assert all(not f["conflict"] for f in client.get(url + "/patch").json()["files"])


def test_concurrent_work_on_an_installed_file_survives_failed_batch(client, monkeypatch):
    root = prepare(client)
    url, run = submit(client)
    real = patch_io._install

    def install(source, target):
        real(source, target)
        if target.name == "test_ranges.py":
            (root / SOURCE).write_bytes(b"# external editor changed the applied file")

    monkeypatch.setattr(patch_io, "_install", install)
    response = decision(client, url, run, "apply")
    assert response.status_code == 409 and "原件保留" in response.text
    assert (root / SOURCE).read_bytes() == b"# external editor changed the applied file"
    (backup,) = root.glob(".codepilot-*")
    assert backup.read_bytes() == ORIGINAL.encode() and backup.name in response.text
    assert (root / OLD).exists() and not (root / ADDED).exists()
    assert client.get(url).json() == run


def test_undo_never_recreates_a_parent_the_user_removed(project):
    folder = project.root / "notes"
    folder.mkdir()
    path = folder / "outdated.md"
    path.write_bytes(b"# old")
    edit = EditProject(project.root, "sample", "")
    edit.observe(edit.plan("read_file", {"file": "notes/outdated.md"}))
    patch = propose(edit, {"operation": "delete", "file": "notes/outdated.md"})
    with patch_io.write_patch(patch, project.root, False, ""):
        pass
    folder.rmdir()
    with (
        pytest.raises(ServiceError, match="上级目录"),
        patch_io.write_patch(patch, project.root, True, ""),
    ):
        pytest.fail("The directory was recreated unexpectedly")
    assert not folder.exists()


def test_repeated_reads_of_different_byte_versions_never_share_permissions(project, monkeypatch):
    edit = EditProject(project.root, "source", "")
    op = edit.plan("read_file", {"file": SOURCE, "end_line": 1})
    edit.observe(op)
    monkeypatch.setattr(edit, "_read", lambda _: b"changed line\nsecond line\n")
    with pytest.raises(TaskFailure, match="两次读取"):
        edit.observe(edit.plan("read_file", {"file": SOURCE, "start_line": 2}))
    assert edit.seen[SOURCE] == {1}


def test_sensitive_summary_and_clipped_source_cannot_be_proposed(project):
    (project.root / SOURCE).write_bytes(b"x" * 8001)
    edit = EditProject(project.root, "source", "")
    edit.observe(edit.plan("read_file", {"file": SOURCE}))
    with pytest.raises(ToolHint, match="完整读取"):
        propose(edit, {"operation": "delete", "file": SOURCE})
    with pytest.raises(TaskFailure, match="说明不可用"):
        edit.plan(
            "propose_patch",
            {
                "summary": "password = example-not-a-real-secret",
                "changes": [{"operation": "add", "file": "new.py", "new_text": "pass"}],
            },
        )
    assert edit.patch is None


def test_unrelated_running_task_blocks_decisions_but_not_history(client):
    root = prepare(client)
    url, run = submit(client)
    other = create(client, request_data(goal="查询项目"))
    await_run(client, other)
    assert client.get(url + "/patch").raise_for_status().json()["patch"]["status"] == "pending"
    assert decision(client, url, run, "apply").status_code == 409
    assert (root / SOURCE).read_bytes() == ORIGINAL.encode()
    client.post(other + "/cancel", json={}).raise_for_status()
    decision(client, url, run, "apply").raise_for_status()
    assert (root / SOURCE).read_bytes() == FIXED.encode()

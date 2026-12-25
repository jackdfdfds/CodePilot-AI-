"""Deletion is scoped to the leaf representing one visible conversation."""

import sqlite3
from contextlib import closing

import pytest
from codepilot.store import Stopped
from conftest import URL, await_run, create, local_client, request_data


def finished(client, goal="直接回答", parent=None):
    return await_run(client, create(client, request_data(goal=goal, parent_id=parent)), "completed")["id"]


def ids(data):
    return [item["id"] for item in data["runs"]]


def remove(client, leaf):
    response = client.delete("/api/conversations/" + leaf)
    response.raise_for_status()
    return response.json()


def restore(client, deleted):
    return client.post("/api/conversations/restore", json={"token": deleted["token"]})


def test_delete_removes_all_turns_not_files_and_undo_restores_full_history(client):
    root = finished(client)
    leaf = finished(client, "继续", root)
    other = finished(client, "直接回答 其他")
    original = client.get("/api/bootstrap").json()
    events = client.get("/api/runs/" + leaf + "/events").json()
    assert client.delete("/api/conversations/" + root).status_code == 409
    with client.websocket_connect(
        "ws://127.0.0.1/api/updates?history=0&after=" + str(original["cursor"]), headers={"origin": URL}
    ) as socket:
        deleted = remove(client, leaf)
        update = socket.receive_json()
        assert update["type"] == "history" and ids(update) == ids(deleted) == [other]
        assert "token" not in update
        for item in (leaf, root):
            assert client.get("/api/runs/" + item).status_code == 404
            assert client.get("/api/runs/" + item + "/events").status_code == 404
        assert ids(client.get("/api/bootstrap").json()) == [other]
        assert all(e["run_id"] == other for e in client.app.state.store.events(0))
        assert client.delete("/api/conversations/" + leaf).status_code == 404
        assert restore(client, deleted).json()["runs"] == original["runs"]
        assert socket.receive_json()["runs"] == original["runs"]
    assert restore(client, deleted).status_code == 410
    assert client.get("/api/runs/" + leaf + "/events").json() == events
    assert client.get("/api/workspaces").json() == original["workspaces"]
    assert (client.test_root / "range_parser.py").is_file()


@pytest.mark.parametrize("first", [0, 1])
def test_branches_share_ancestors_and_support_both_undo_orders(client, first):
    root = finished(client)
    left = finished(client, "分支甲", root)
    right = finished(client, "分支乙", root)
    before = client.get("/api/bootstrap").json()["runs"]
    removed = [remove(client, left), remove(client, right)]
    assert ids(removed[0]) == [right, root] and ids(removed[1]) == []
    assert ids(restore(client, removed[first]).json()) == [[left, right][first], root]
    assert restore(client, removed[1 - first]).json()["runs"] == before


def test_expiry_erases_events_and_keeps_cursor_after_restart(db):
    with local_client(db) as client:
        leaf = finished(client)
        previous = client.get("/api/bootstrap").json()["cursor"]
        deleted = remove(client, leaf)
        store = client.app.state.store
        with store.changed, store.db:
            store.db.execute("UPDATE removed_turns SET expires=0")
        assert restore(client, deleted).status_code == 410
        store.purge_removed()
    with closing(sqlite3.connect(db)) as sql:
        for table in ("runs", "events", "removed_turns"):
            assert sql.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    with local_client(db) as client:
        info = client.get("/api/bootstrap").json()
        assert not info["runs"] and info["cursor"] == previous
        assert finished(client) != leaf
        assert client.get("/api/bootstrap").json()["cursor"] > previous


def test_no_active_removal_cross_origin_or_deleted_followup(client):
    root = finished(client)
    uri = "/api/conversations/" + root
    assert client.delete(uri, headers={"origin": "https://example.com"}).status_code == 403
    assert client.post("/api/conversations/restore", json={"token": "../bad"}).status_code == 422
    other = await_run(client, create(client))
    assert client.delete("/api/conversations/" + other["id"]).status_code == 409
    assert ids(remove(client, root)) == [other["id"]]
    assert client.get("/api/runs/" + other["id"]).json() == other
    client.post("/api/runs/" + other["id"] + "/cancel", json={}).raise_for_status()
    deleted = client.post("/api/runs", json=request_data(parent_id=root, workspace_id=other["workspace_id"]))
    assert deleted.status_code == 404


def test_cancel_then_delete_cannot_recreate_runs_from_late_workers(client):
    path = create(client)
    run = await_run(client, path)
    store = client.app.state.store
    # Keep the worker asleep until the user has performed both operations.
    with store.changed:
        store.cancel(run["id"])
        deletion = store.remove_conversation(run["id"])
        with pytest.raises(Stopped):
            store.wait_for_decision(run["id"])
        with pytest.raises(Stopped), store.update(run["id"], "run.failed"):
            pytest.fail("cancelled worker cannot write")
    assert client.get(path).status_code == 404
    assert restore(client, deletion).status_code == 200
    assert client.get(path).json()["status"] == "cancelled"
    assert client.get(path + "/events").json()[-1]["kind"] == "run.cancelled"


def test_restore_recent_group_in_one_history_update_without_other_tabs_or_expired_items(client):
    gone = finished(client, "直接回答 过期")
    sibling = finished(client, "直接回答 另一个标签页")
    root = finished(client, "直接回答 分支")
    left = finished(client, "分支左", root)
    right = finished(client, "分支右", root)
    expired = remove(client, gone)["token"]
    separate = remove(client, sibling)
    first = remove(client, left)["token"]
    second = remove(client, right)
    store = client.app.state.store
    with store.changed, store.db:
        store.db.execute("UPDATE removed_turns SET expires=0 WHERE token=?", (expired,))
    endpoint = "/api/conversations/restore"
    assert client.post(endpoint, json={"token": first, "also": ["invalid"]}).status_code == 422
    data = {"token": expired, "also": [first, second["token"], first]}
    response = client.post(endpoint, json=data).json()
    assert response["history_version"] == second["history_version"] + 1
    assert ids(response) == [right, left, root]
    assert client.post(endpoint, json=data).status_code == 410
    assert ids(restore(client, separate).json()) == [right, left, root, sibling]

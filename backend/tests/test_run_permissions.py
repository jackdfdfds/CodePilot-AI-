"""A live read grant is bound to one waiting operation and its frozen project."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from conftest import FILES, approve, await_run, create, local_client, pending_endpoint, request_data
from test_provider import call, reply

GRANT = {"allow": True, "allow_for_run": True}


@pytest.mark.parametrize("selected", [[], [FILES[0]]])
def test_grant_covers_only_this_run_and_selected_scope(client, selected):
    data = request_data(selected_files=selected)
    path = create(client, data)
    waiting = await_run(client, path)
    endpoint = pending_endpoint(path, waiting)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(
            r.status_code == 200 for r in pool.map(lambda _: client.post(endpoint, json=GRANT), range(4))
        )
    run = await_run(client, path, "completed")
    assert run["read_grant_id"] == waiting["rounds"][0]["actions"][0]["id"]
    assert not run["allow_selected"]
    ops = [a for step in run["rounds"] for a in step["actions"]]
    assert all(op["scoped"] and op["status"] == "done" for op in ops)
    assert [op["file"] for op in ops[1:]] == (selected or list(FILES))
    if selected:
        assert FILES[1] not in str(run)
    events = [e["kind"] for e in client.get(path + "/events").json()]
    assert events.count("action.granted_for_run") == events.count("action.waiting") == 1
    assert events.count("action.approved_from_scope") == len(ops) - 1
    assert events.count("action.executed") == len(ops)
    assert client.post(endpoint, json={"allow": True}).status_code == 409
    assert client.post(path + "/actions/" + ops[-1]["id"], json=GRANT).status_code == 409
    assert create(client, data) == path
    another = create(client, request_data(selected_files=selected))
    assert await_run(client, another)["read_grant_id"] is None


def test_old_queued_rejected_or_cancelled_action_cannot_grant_access(client):
    path = create(client)
    first = await_run(client, path)
    endpoint = pending_endpoint(path, first)
    for invalid in [{"allow": False, "allow_for_run": True}, {"allow": True, "allow_for_run": "yes"}]:
        assert client.post(endpoint, json=invalid).status_code == 422
    approve(client, path, first)
    second = await_run(client, path, revision=first["revision"])
    queued = path + "/actions/" + second["rounds"][-1]["actions"][-1]["id"]
    assert client.post(queued, json=GRANT).status_code == 409
    assert client.post(endpoint, json=GRANT).status_code == 409
    assert client.get(path).json() == second
    rejected = pending_endpoint(path, second)
    client.post(rejected, json={"allow": False}).raise_for_status()
    third = await_run(client, path, revision=second["revision"])
    assert client.post(rejected, json=GRANT).status_code == 409
    assert not third["read_grant_id"]
    cancelled = client.post(path + "/cancel", json={}).json()
    assert client.post(queued, json=GRANT).status_code == 409
    assert client.get(path).json() == cancelled


def test_denied_file_stays_excluded_after_grant_and_followup_waits(db):
    responses = iter(
        [
            reply(calls=[call(1, "read_file", file=FILES[0]), call(2, "list_files")]),
            reply(
                calls=[
                    call(3, "search_code", query="parse_ranges"),
                    call(4, "read_file", file=FILES[0], start_line=2),
                    call(5, "read_file", file=FILES[1]),
                ]
            ),
            reply("已检查测试"),
            reply(calls=[call(6, "list_files")]),
        ]
    )
    with local_client(db, transport=httpx.MockTransport(lambda _: next(responses))) as client:
        path = create(client)
        first = await_run(client, path)
        client.post(pending_endpoint(path, first), json={"allow": False}).raise_for_status()
        second = await_run(client, path, revision=first["revision"])
        client.post(pending_endpoint(path, second), json=GRANT).raise_for_status()
        run = await_run(client, path, "completed")
        denied, directory, search, repeated, allowed = [a for s in run["rounds"] for a in s["actions"]]
        assert denied["status"] == repeated["status"] == "rejected"
        assert directory["result"] == FILES[1] and "已检查 1 个文件" in search["result"]
        assert "def test_range" in allowed["result"] and "def parse_ranges" not in str(run)
        follow = create(client, request_data(parent_id=run["id"]))
        assert await_run(client, follow)["read_grant_id"] is None


def test_run_grant_cannot_expand_a_selection(db):
    responses = iter(
        [reply(calls=[call(1, "list_files")]), reply(calls=[call(2, "read_file", file=FILES[1])])]
    )
    with local_client(db, transport=httpx.MockTransport(lambda _: next(responses))) as client:
        path = create(client, request_data(selected_files=[FILES[0]]))
        client.post(pending_endpoint(path, await_run(client, path)), json=GRANT).raise_for_status()
        run = await_run(client, path, "failed")
        assert "授权范围" in run["error"] and FILES[1] not in str(run)


def test_stop_during_granted_run_discards_further_actions(db):
    started, resume, finished = Event(), Event(), Event()

    def provider(req):
        if len(json.loads(req.content)["messages"]) == 2:
            return reply(calls=[call(1, "list_files")])
        started.set()
        assert resume.wait(3)
        finished.set()
        return reply(calls=[call(2, "read_file", file=FILES[0])])

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        path = create(client)
        client.post(pending_endpoint(path, await_run(client, path)), json=GRANT).raise_for_status()
        assert started.wait(3)
        cancelled = client.post(path + "/cancel", json={}).json()
        resume.set()
        assert finished.wait(3)
        assert client.get(path).json() == cancelled
        assert cancelled["status"] == "cancelled"
        assert cancelled["rounds"][1]["actions"] == []
        assert client.get(path + "/events").json()[-1]["kind"] == "run.cancelled"

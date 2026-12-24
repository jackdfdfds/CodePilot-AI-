from concurrent.futures import ThreadPoolExecutor

import pytest
from codepilot.samples import samples
from codepilot.tools import FILES, Practice, TaskFailure, parse_tool
from conftest import URL, approve, await_run, create, local_client, pending_endpoint, request_data
from starlette.websockets import WebSocketDisconnect


def test_replays_are_inert_and_sanitized(client):
    repair, real = samples()
    assert (len(real.rounds), sum(len(s.actions) for s in real.rounds)) == (8, 9)
    assert real.exit_status is None and real.status == "incomplete"
    assert [a.file for a in real.rounds[1].actions] == list(FILES)
    assert sum(step.usage.prompt for step in real.rounds) == 16235
    assert all(s.actions[0].result == "" and s.actions[0].warning for s in real.rounds[5:7])
    assert real.rounds[7].actions[0].result
    assert repair.status == "submitted" and len(repair.rounds) == 6
    assert not repair.rounds[2].actions and "FormatError" in repair.rounds[2].warning
    assert [repair.rounds[n].actions[0].returncode for n in (0, 4, 5)] == [1, 0, None]
    assert all(r.usage is None for r in repair.rounds)
    for run in [repair, real]:
        path = "/api/runs/" + run.id
        response = client.get(path)
        assert response.json() == run.model_dump()
        assert not any(
            key in response.text.lower()
            for key in ["users\\\\", "d:\\\\", ".exe", "bearer ", "api_key", "reasoning_content", "sk-"]
        )
        assert client.post(path + "/cancel", json={}).status_code == 409
        op_id = run.rounds[0].actions[0].id
        assert client.post(path + "/actions/" + op_id, json={"allow": True}).status_code == 409
        assert client.get(path + "/events").json() == []


def test_approval_feedback_and_idempotence(client):
    data = request_data()
    path = create(client, data)
    run = await_run(client, path)
    assert create(client, data) == path
    assert client.post("/api/runs", json=request_data()).status_code == 409
    assert client.post("/api/runs", json={**data, "goal": "另一个任务"}).status_code == 409
    endpoint = pending_endpoint(path, run)
    assert client.post(path + "/actions/not-an-action", json={"allow": True}).status_code == 404
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert [
            r.status_code for r in pool.map(lambda _: client.post(endpoint, json={"allow": True}), range(4))
        ] == [200] * 4
    second = await_run(client, path, revision=run["revision"])
    actions = second["rounds"][1]["actions"]
    assert [a["status"] for a in actions] == ["waiting", "queued"]
    assert client.post(path + "/actions/" + actions[-1]["id"], json={"allow": True}).status_code == 409
    denied = pending_endpoint(path, second)
    client.post(denied, json={"allow": False, "feedback": "跳过实现，只看测试"}).raise_for_status()
    assert client.post(denied, json={"allow": True}).status_code == 409
    third = await_run(client, path, revision=second["revision"])
    approve(client, path, third)
    final = await_run(client, path, "completed")
    op1, op2 = final["rounds"][1]["actions"]
    assert op1["result"] is None and op1["feedback"] == "跳过实现，只看测试" and op1["status"] == "rejected"
    assert "def test_" in op2["result"] and "def parse_ranges" not in str(final)
    events = client.get(path + "/events").json()
    assert [e["revision"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["kind"] == "run.completed"
    assert len([e for e in events if e["kind"] == "action.executed"]) == 2
    assert len({e["cursor"] for e in events}) == len(events)


def test_stopped_partial_run_and_restart(db):
    with local_client(db) as client:
        path = create(client)
        first = await_run(client, path)
        approve(client, path, first)
        second = await_run(client, path, revision=first["revision"])
        pending = pending_endpoint(path, second)
        cancelled = client.post(path + "/cancel", json={}).json()
        assert cancelled["rounds"][0]["actions"][0]["result"] == "\n".join(FILES)
        assert all(
            a["status"] == "cancelled" and a["result"] is None for a in cancelled["rounds"][1]["actions"]
        )
        assert client.post(pending, json={"allow": True}).status_code == 409
        assert client.post(path + "/cancel", json={}).json() == cancelled
        abandoned = create(client)
        await_run(client, abandoned)
    with local_client(db) as client:
        assert client.get(path).json() == cancelled
        abandoned_state = client.get(abandoned).json()
        assert abandoned_state["status"] == "failed" and "退出" in abandoned_state["error"]
        assert len([e for e in client.get(path + "/events").json() if e["kind"] == "action.executed"]) == 1


def test_second_server_cannot_interrupt_existing_approval(db):
    with local_client(db) as first:
        path = create(first)
        waiting = await_run(first, path)
        with pytest.raises(RuntimeError, match="独占任务库"), local_client(db):
            pytest.fail("Second server claimed a database with a live worker")
        assert first.get(path).json() == waiting
        approve(first, path, waiting)
        assert await_run(first, path, revision=waiting["revision"])["rounds"][0]["actions"][0]["result"]


def test_resume_websocket_without_reexecution(client):
    with client.websocket_connect("ws://127.0.0.1/api/updates?after=0", headers={"origin": URL}) as ws:
        path = create(client)
        msg = ws.receive_json()
        assert msg["events"][0]["kind"] == "run.created"
        first = await_run(client, path)
    cursor = client.get("/api/bootstrap").json()["cursor"]
    approve(client, path, first)
    second = await_run(client, path, revision=first["revision"])
    with client.websocket_connect(
        f"ws://127.0.0.1/api/updates?after={cursor}", headers={"origin": URL}
    ) as ws:
        update = ws.receive_json()
        assert update["events"][0]["cursor"] == cursor + 1
        assert update["events"][-1]["revision"] == second["revision"]
        assert sum(e["kind"] == "action.executed" for e in update["events"]) == 1


def test_same_origin_and_no_credentials_in_errors(client):
    data = request_data("deepseek")
    assert client.post("/api/runs", json=data).status_code == 409
    assert (
        client.post("/api/runs", json=data, headers={"Origin": "https://foreign.invalid"}).status_code == 403
    )
    assert client.get("/api/bootstrap", headers={"Host": "not-local.invalid"}).status_code == 400
    assert client.post("/api/runs", data=data).status_code == 415
    private = "sk-" + "privatevalue" * 3
    for invalid in [
        {"goal": private},
        {"extra": private},
        {"goal": "   "},
        {"consent": "true"},
        {"project": "../"},
    ]:
        response = client.post("/api/runs", json={**data, **invalid})
        assert response.status_code == 422 and private not in response.text
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "ws://127.0.0.1/api/updates", headers={"origin": "https://foreign.invalid"}
        ):
            pytest.fail("cross-origin websocket accepted")


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("write_file", {}),
        ("bash", {"command": "not-allowed"}),
        ("list_files", {"path": ".."}),
        ("read_file", {"file": "../range_parser.py"}),
        ("read_file", {"file": ".env"}),
        ("read_file", {"file": "test_range_parser.py", "extra": True}),
        ("read_file", {"file": []}),
    ],
)
def test_unauthorized_tools(name, args):
    with pytest.raises(TaskFailure, match="未开放"):
        parse_tool(name, args)


def test_changed_content_cannot_be_exported(tmp_path):
    path = tmp_path / "range_parser.py"
    path.write_text("private content", encoding="utf-8")
    op = parse_tool("read_file", {"file": path.name})
    with pytest.raises(TaskFailure, match="不一致"):
        Practice(tmp_path).observe(op)

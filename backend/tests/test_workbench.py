from concurrent.futures import ThreadPoolExecutor

import pytest
from codepilot.tools import TaskFailure
from conftest import FILES, URL, approve, await_run, create, local_client, pending_endpoint, request_data
from starlette.websockets import WebSocketDisconnect


def test_empty_workbench_requires_an_actual_project(client):
    bootstrap = client.get("/api/bootstrap").json()
    assert bootstrap["workspaces"] == [] and bootstrap["runs"] == []
    assert bootstrap["output_limit"] == 3072
    for route in ["/api/context/comparison", "/api/runs/sample-repair", "/api/runs/sample-analysis"]:
        assert client.get(route).status_code == 404
    for invalid in [request_data(mode="demo"), request_data(workspace_id="practice"), {}]:
        assert client.post("/api/runs", json=invalid).status_code == 422
    assert client.get("/api/bootstrap").json() == bootstrap


def test_approval_feedback_and_idempotence(client):
    data = request_data()
    path = create(client, data)
    run = await_run(client, path)
    assert create(client, data) == path
    assert client.post("/api/runs", json=request_data(workspace_id=data["workspace_id"])).status_code == 409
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


def test_no_key_does_not_run_a_request(db):
    with local_client(db, key="") as client:
        assert client.get("/api/bootstrap").json()["deepseek_enabled"] is False
        assert client.post("/api/runs", json=request_data()).status_code == 409


def test_same_origin_and_no_credentials_in_errors(client):
    data = request_data()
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
def test_unauthorized_tools(project, name, args):
    with pytest.raises(TaskFailure, match="范围"):
        project.plan(name, args)


def test_changed_content_cannot_be_exported(project):
    path = project.root / FILES[0]
    op = project.plan("read_file", {"file": path.name})
    path.write_text("private content", encoding="utf-8")
    with pytest.raises(TaskFailure, match="变化"):
        project.observe(op)

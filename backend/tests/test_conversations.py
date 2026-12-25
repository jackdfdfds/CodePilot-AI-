"""Exercise workspace-scoped grants, multi-turn privacy and upgrades using real local files."""

import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from codepilot import OUTPUT_LIMIT
from codepilot.providers import DeepSeekModel
from codepilot.tools import TaskFailure
from conftest import FILES, await_run, create, local_client, make_project, register_project, request_data
from test_provider import KEY, call, reply


def test_selected_grant_needs_files_and_cannot_expand(client):
    ws = register_project(client)
    for selected in [[], ["missing.py"], [FILES[0], FILES[0]]]:
        response = client.post(
            "/api/runs", json=request_data(workspace_id=ws, allow_selected=True, selected_files=selected)
        )
        assert response.status_code == 422
    assert not client.get("/api/bootstrap").json()["runs"]
    data = request_data(workspace_id=ws, allow_selected=True, selected_files=[FILES[0]])
    path = create(client, data)
    run = await_run(client, path, "completed")
    assert run["allow_selected"]
    ops = [a for step in run["rounds"] for a in step["actions"]]
    assert [a["tool"] for a in ops] == ["list_files", "read_file"]
    assert all(a["scoped"] and a["status"] == "done" for a in ops)
    assert FILES[1] not in str(run) and "def parse_ranges" in ops[1]["result"]
    kinds = [e["kind"] for e in client.get(path + "/events").json()]
    assert kinds.count("action.approved_from_scope") == 2 and "action.waiting" not in kinds
    assert create(client, data) == path
    assert client.post("/api/runs", json={**data, "allow_selected": False}).status_code == 409


def test_explicit_scope_rejects_model_request_for_other_file(db):
    sent = []

    def provider(req):
        sent.append(json.loads(req.content))
        return reply(calls=[call(1, "read_file", file=FILES[1])])

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        path = create(cli, request_data(allow_selected=True, selected_files=[FILES[0]]))
        run = await_run(cli, path, "failed")
        assert len(sent) == 1 and FILES[0] in str(sent) and FILES[1] not in str(sent)
        assert "授权范围" in run["error"]
        assert not any(e["kind"].startswith("action.") for e in cli.get(path + "/events").json())


def test_followup_sends_only_one_exchange_never_inherits_a_grant(db):
    sent = []

    def provider(req):
        sent.append(json.loads(req.content))
        if len(sent) == 1:
            return reply(calls=[call(1, "read_file", file=FILES[0])])
        if len(sent) == 2:
            return reply("不会转发的开头" + "中" * 8000 + "上一轮结尾")
        if len(sent) == 3:
            return reply("第二个回答")
        return reply(calls=[call(2, "list_files")])

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        first = create(cli, request_data(goal="第一个问题", allow_selected=True, selected_files=[FILES[0]]))
        one = await_run(cli, first, "completed")
        assert "def parse_ranges" in str(sent[1])
        second = create(cli, request_data(goal="第二个问题", parent_id=one["id"]))
        two = await_run(cli, second, "completed")
        prompt = sent[2]["messages"]
        assert [m["role"] for m in prompt] == ["system", "user"]
        assert "第一个问题" in str(prompt) and "上一轮结尾" in str(prompt)
        assert "不会转发的开头" not in str(prompt)
        assert "def parse_ranges" not in str(prompt) and FILES[0] not in str(prompt)
        assert not two["allow_selected"] and two["selected_files"] == []
        third = create(cli, request_data(goal="第三个问题", parent_id=two["id"], selected_files=[FILES[0]]))
        three = await_run(cli, third)
        assert "第二个问题" in str(sent[3]) and "第二个回答" in str(sent[3])
        assert "第一个问题" not in str(sent[3]) and FILES[0] not in str(sent[3])
        assert three["rounds"][0]["actions"][0]["scoped"] is False
        cli.post(third + "/cancel", json={}).raise_for_status()
        conflict = cli.post(
            "/api/runs",
            json=request_data(
                workspace_id=one["workspace_id"], request_id="no-bad-parent", parent_id=three["id"]
            ),
        )
        assert conflict.status_code == 422
        other = make_project(db.parent / "other")
        workspace = cli.post("/api/workspaces", json={"path": str(other)}).json()
        cross = cli.post("/api/runs", json=request_data(workspace_id=workspace["id"], parent_id=one["id"]))
        assert cross.status_code == 422 and len(sent) == 4


def limited(content, reason="length", calls=None):
    raw = json.loads(reply(content, calls).content)
    raw["choices"][0]["finish_reason"] = reason
    return httpx.Response(200, json=raw)


def test_text_length_preserves_usage_and_can_be_continued_without_auto_retry(db):
    sent = []

    def provider(req):
        sent.append(json.loads(req.content))
        return limited("只返回前半段") if len(sent) == 1 else reply("继续生成的内容")

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        path = create(cli)
        run = await_run(cli, path, "incomplete")
        assert len(sent) == 1 and sent[0]["max_tokens"] == OUTPUT_LIMIT
        assert run["answer"] == "只返回前半段" and run["exit_status"] == "Length"
        assert run["rounds"][0]["usage"] == {"prompt": 50, "completion": 10}
        assert cli.get(path + "/events").json()[-1]["kind"] == "run.incomplete"
        next_path = create(cli, request_data(goal="继续", parent_id=run["id"]))
        assert await_run(cli, next_path, "completed")["answer"] == "继续生成的内容"
        assert len(sent) == 2 and "只返回前半段" in str(sent[1])


@pytest.mark.parametrize(
    "failure",
    [
        limited("部分内容", calls=[call(1, "read_file", file=FILES[0])]),
        limited(""),
        limited("被过滤的回答", "content_filter"),
        limited(KEY),
    ],
)
def test_partial_tools_or_unsafe_text_never_reach_the_user(db, failure):
    with local_client(db, transport=httpx.MockTransport(lambda _: failure)) as cli:
        path = create(cli)
        run = await_run(cli, path, "failed")
        assert not run["answer"] and not run["rounds"][0]["actions"]
        assert "被过滤" not in str(run) and KEY not in str(run)


def test_incomplete_summary_is_not_reused(project):
    model = DeepSeekModel(KEY, httpx.MockTransport(lambda _: limited("半段摘要")), project=project)
    with pytest.raises(TaskFailure, match="长度上限"):
        model.query_text([])


def test_upgrade_preserves_real_answers_and_filters_demo_rows_without_deleting(db):
    with local_client(db) as cli:
        path = create(cli, request_data(goal="直接回答"))
        run = await_run(cli, path, "completed")
    hidden = uuid4().hex
    with closing(sqlite3.connect(db)) as sql, sql:
        head, doc = map(json.loads, sql.execute("SELECT head, document FROM runs").fetchone())
        for obj in [head, doc]:
            for key in ("parent_id", "workspace_id", "allow_selected"):
                obj.pop(key, None)
        sql.execute("UPDATE runs SET head=?,document=?", (json.dumps(head), json.dumps(doc)))
        for obj in [head, doc]:
            obj.update(mode="demo", id=hidden, workspace_id="practice")
        sql.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?)",
            (hidden, uuid4().hex, "completed", json.dumps(head), json.dumps(doc)),
        )
        sql.execute("INSERT INTO events(run_id,revision,kind,at) VALUES(?,1,'run.created','')", (hidden,))
    with local_client(db) as cli:
        data = cli.get("/api/bootstrap").json()
        assert len(data["runs"]) == 1 and data["runs"][0]["id"] == run["id"]
        assert cli.get(path).json()["answer"] == run["answer"]
        assert cli.get("/api/runs/" + hidden).status_code == 404
        assert all(e["run_id"] == run["id"] for e in cli.app.state.store.events(0))
    with closing(sqlite3.connect(db)) as sql:
        assert sql.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2

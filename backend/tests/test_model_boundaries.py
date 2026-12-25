import json
import sqlite3
from contextlib import closing

import httpx
import pytest
from conftest import (
    FILES,
    approve,
    await_run,
    create,
    local_client,
    pending_endpoint,
    register_project,
    request_data,
)
from test_catalog import claude, configure, path_for
from test_provider import call, reply


def test_history_must_be_explicitly_shared_and_request_identifiers_bind_the_target(db):
    sent = []

    def provider(req):
        sent.append(json.loads(req.content))
        if len(sent) == 1:
            return reply(calls=[call(1, "read_file", file=FILES[0])])
        return reply("第一轮已核实" if len(sent) == 2 else "新服务的回答")

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        configure(client)
        original = request_data(goal="原始问题")
        path = create(client, original)
        pending = await_run(client, path)
        assert client.delete(path_for("openai")).status_code == 409
        assert client.post(path_for("openai"), json={"key": "new-other-key"}).status_code == 409
        approve(client, path, pending)
        run = await_run(client, path, "completed")
        assert "def parse_ranges" in str(sent[1])
        for change in ({"provider": "openai"}, {"model": "deepseek-v4-pro"}):
            assert client.post("/api/runs", json={**original, **change}).status_code == 409
        follow = request_data(
            provider="openai", goal="继续提问", parent_id=run["id"], workspace_id=run["workspace_id"]
        )
        response = client.post("/api/runs", json=follow)
        assert response.status_code == 422 and "上一轮" in response.text
        assert len(sent) == 2
        after = create(client, {**follow, "share_history": True})
        result = await_run(client, after, "completed")
        assert result["provider"] == "openai" and result["model"] == "gpt-5.4-mini"
        assert "第一轮已核实" in str(sent[-1]) and "原始问题" in str(sent[-1])
        assert "def parse_ranges" not in str(sent[-1]) and FILES[0] not in str(sent[-1])
        assert client.delete(path_for("openai")).status_code == 200
        assert client.get(after).json() == result
        assert client.post("/api/runs", json={**follow, "share_history": True}).status_code == 409
        assert len(sent) == 3


def test_unknown_missing_mismatched_or_client_supplied_routes_cannot_fall_back(db):
    requests = []
    with local_client(db, transport=httpx.MockTransport(requests.append)) as c:
        wid = register_project(c)
        for params in [
            {"provider": "not-found"},
            {"provider": "qwen"},
            {"provider": "anthropic", "model": "gpt-5.4"},
            {"provider": "openai", "mode": "deepseek"},
            {"model": "unknown-id"},
            {"model": ""},
            {"provider": "deepseek", "model": "deepseek-chat"},
            {"base_url": "https://invalid/"},
            {"api_key": "arbitrary-pass-through"},
        ]:
            result = c.post("/api/runs", json=request_data(workspace_id=wid, **params))
            assert result.status_code in {409, 422}
        assert not requests and not c.get("/api/bootstrap").json()["runs"]


def test_all_configured_credentials_are_filtered_across_providers(db):
    private = "not-a-standard-prefix-secret"
    sent = []

    def provider(req):
        sent.append(json.loads(req.content))
        if len(sent) == 1:
            return reply(calls=[call(1, "read_file", file=FILES[0])])
        return reply(private)

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        wid = register_project(client)
        configure(client, key=private)
        (client.test_root / FILES[0]).write_text(private)
        prefix = "/api/workspaces/" + wid
        assert client.post(prefix + "/preview", json={"file": FILES[0]}).status_code == 422
        assert client.post(prefix + "/search", json={"query": private}).status_code == 422
        assert client.post("/api/runs", json=request_data(goal=private, workspace_id=wid)).status_code == 422
        path = create(client)
        run = await_run(client, path)
        denied = client.post(pending_endpoint(path, run), json={"allow": False, "feedback": private})
        assert denied.status_code == 422
        approve(client, path, run)
        assert "拦截" in await_run(client, path, "failed")["error"]
        path = create(client)
        assert "安全展示" in await_run(client, path, "failed")["error"]
        assert len(sent) == 2 and private not in str(sent)
    assert private.encode() not in db.read_bytes()


def test_pre_catalog_deepseek_history_keeps_original_model(db):
    with local_client(db) as c:
        path = create(c, request_data(goal="直接回答"))
        run = await_run(c, path, "completed")
    with closing(sqlite3.connect(db)) as conn, conn:
        head, doc = map(json.loads, conn.execute("SELECT head,document FROM runs").fetchone())
        for item in [head, doc]:
            item.pop("provider")
            item["mode"] = "deepseek"
        head.pop("model")
        doc.pop("share_history")
        doc["model"] = "deepseek-chat"
        conn.execute("UPDATE runs SET head=?,document=?", (json.dumps(head), json.dumps(doc)))
    with local_client(db) as c:
        for item in [c.get("/api/bootstrap").json()["runs"][0], c.get(path).json()]:
            assert item["model"] == "deepseek-chat" and item["provider"] == "deepseek"
        assert c.get(path).json()["answer"] == run["answer"]
        assert c.get(path + "/events").json()[-1]["kind"] == "run.completed"
        configure(c)
        data = request_data(provider="openai", parent_id=run["id"], workspace_id=run["workspace_id"])
        assert c.post("/api/runs", json=data).status_code == 422


@pytest.mark.parametrize(
    "failure",
    [
        claude(
            {"type": "tool_use", "id": "a", "name": "read_file", "input": {"file": FILES[0]}},
            reason="max_tokens",
        ),
        claude({"type": "text", "text": "private-body"}, reason="refusal"),
        claude({"type": "tool_use", "id": "a", "name": "bash", "input": {}}, reason="tool_use"),
        claude({"type": "text", "text": "private-body"}, reason="pause_turn"),
        httpx.Response(401, text="private-body"),
        httpx.Response(307, headers={"location": "https://invalid/"}),
    ],
)
def test_claude_rejects_incomplete_or_disallowed_actions_and_redirects(db, failure):
    sent = []

    def provider(req):
        sent.append(req.url.host)
        return failure

    with local_client(db, transport=httpx.MockTransport(provider)) as c:
        configure(c, "anthropic")
        path = create(c, request_data(provider="anthropic"))
        run = await_run(c, path, "failed")
        assert sent == ["api.anthropic.com"]
        assert not run["answer"] and "private-body" not in str(run) and not run["rounds"][0]["actions"]


@pytest.mark.parametrize("upgraded", [False, True])
def test_duplicate_environment_keys_do_not_enable_another_provider(db, monkeypatch, upgraded):
    from codepilot.catalog import KEY_NAMES

    for name in KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    if upgraded:
        with local_client(db) as c:
            path = create(c, request_data(goal="直接回答"))
            await_run(c, path, "completed")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("""UPDATE runs SET head=json_set(head, '$.mode','deepseek'),
                            document=json_set(document, '$.mode','deepseek')""")
    repeated = "some-reused-test-value"
    monkeypatch.setenv("DEEPSEEK_API_KEY", repeated)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "  " + repeated + " ")
    monkeypatch.setenv("OPENAI_API_KEY", "separate-credential")
    sent = []

    def provider(req):
        sent.append(req)
        return reply("ok")

    with local_client(db, key=None, transport=httpx.MockTransport(provider)) as c:
        wid = register_project(c)
        info = c.get("/api/providers").json()
        p = {p["id"]: p for p in info["providers"]}
        assert p["openai"]["configured"]
        assert p["deepseek"]["configured"] is upgraded
        assert p["qwen"]["source"] == "conflict" and not p["qwen"]["configured"]
        assert repeated not in str(info)
        assert c.post("/api/runs", json=request_data(provider="qwen", workspace_id=wid)).status_code == 409
        assert (
            c.post(
                "/api/runs", json=request_data(provider="openai", goal=repeated, workspace_id=wid)
            ).status_code
            == 422
        )
        assert c.post(path_for("qwen"), json={"key": repeated}).status_code == 422
        assert not sent
        configure(c, provider="qwen", key="ui-separate-test-value")
        run = create(c, request_data(provider="qwen", workspace_id=wid))
        await_run(c, run, "completed")
        assert len(sent) == 1 and sent[0].url.host == "dashscope.aliyuncs.com"
        assert sent[0].headers["authorization"] == "Bearer ui-separate-test-value"
        assert repeated not in str(sent[0].headers) and repeated.encode() not in sent[0].content
        assert c.delete(path_for("qwen")).json() == info

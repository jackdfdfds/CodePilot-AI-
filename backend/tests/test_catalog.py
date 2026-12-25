"""Exercise every provider contract through the local HTTP API. Never call a remote service."""

import json

import httpx
import pytest
from codepilot.catalog import KEY_NAMES, PROVIDERS
from codepilot.keyfile import KeyFile
from conftest import (
    FILES,
    approve,
    await_run,
    create,
    local_client,
    request_data,
)
from test_provider import KEY, call, reply


def path_for(provider):
    return f"/api/providers/{provider}/credential"


def configure(client, provider="openai", key="other-provider-credential", *, remember=False):
    response = client.post(path_for(provider), json={"key": key, "remember": remember})
    assert response.status_code == 200
    assert key not in response.text
    return next(p for p in response.json()["providers"] if p["id"] == provider)


def claude(*items, reason="end_turn", tokens=61):
    return httpx.Response(
        200,
        json={
            "stop_reason": reason,
            "content": items,
            "usage": {"input_tokens": tokens, "output_tokens": 7},
        },
    )


def test_key_management_is_write_only_isolated_and_not_a_network_probe(db, monkeypatch):
    sent = []
    for name in KEY_NAMES:
        monkeypatch.setenv(name, "ambient-value")
    key = "other-provider-credential"
    with local_client(db, transport=httpx.MockTransport(sent.append)) as client:
        first = client.get("/api/providers").json()
        assert [p["id"] for p in first["providers"] if p["configured"]] == ["deepseek"]
        assert len(first["providers"]) == 6
        assert client.post(path_for("somewhere"), json={"key": key}).status_code == 422
        assert (
            client.post(path_for("openai"), json={"key": key, "url": "https://invalid/"}).status_code == 422
        )
        assert client.post(path_for("openai"), json={"key": KEY}).status_code == 422
        for bad in (123, "short", "abcdefg\nx", "试试中文abcdef", "abc" * 400):
            response = client.post(path_for("openai"), json={"key": bad})
            assert response.status_code == 422 and str(bad) not in response.text
        assert (
            client.post(
                path_for("openai"), json={"key": key}, headers={"Origin": "https://invalid"}
            ).status_code
            == 403
        )
        assert client.delete(path_for("deepseek")).status_code == 409
        assert client.post(path_for("deepseek"), json={"key": key}).status_code == 409
        p = configure(client)
        assert p["source"] == "session" and p["configured"]
        assert key not in repr(client.app.state.catalog.resolve("openai", None))
        for url in ["/api/bootstrap", "/api/providers"]:
            resp = client.get(url)
            assert resp.headers["cache-control"] == "no-store"
            assert all(secret not in resp.text for secret in (KEY, key, "ambient-value"))
        assert client.delete(path_for("openai"), headers={"Origin": "https://invalid"}).status_code == 403
        assert client.delete(path_for("openai")).json() == first
        configure(client)
    assert sent == []
    assert key.encode() not in db.read_bytes()
    with local_client(db) as client:
        assert client.get("/api/providers").json() == first


def test_offline_disables_env_and_configuration(db, monkeypatch):
    for name in KEY_NAMES:
        monkeypatch.setenv(name, "offline-value-" + name)
    with local_client(db, key=None, offline=True) as client:
        info = client.get("/api/bootstrap").json()
        assert info["offline"] and not info["can_remember"]
        assert not any(p["configured"] for p in info["providers"])
        assert client.post(path_for("openai"), json={"key": "another-key"}).status_code == 409
        assert client.post("/api/runs", json=request_data()).status_code == 409
    with local_client(db, key=None) as client:
        info = client.get("/api/bootstrap").json()
        assert all(p["configured"] and p["source"] == "environment" for p in info["providers"])
        assert set(p["env"] for p in info["providers"]) == KEY_NAMES
        assert "offline-value" not in str(info)


@pytest.mark.skipif(not KeyFile.available, reason="Requires Windows DPAPI")
def test_dpapi_restart_scope_replacement_and_removal(db):
    first = "local-test-only-one"
    key_file = KeyFile(db, "openai")
    with local_client(db) as client:
        assert configure(client, key=first, remember=True)["source"] == "windows"
        encrypted = key_file.path.read_bytes()
        assert first.encode() not in encrypted
        assert configure(client, key="new-local-test-value", remember=True)["source"] == "windows"
        assert encrypted != key_file.path.read_bytes()
        assert client.app.state.catalog.resolve("openai", None).key == "new-local-test-value"
    with local_client(db, offline=True) as client:
        assert not client.app.state.catalog.secrets
        assert client.delete(path_for("openai")).status_code == 409
    other = KeyFile(db, "qwen")
    other.path.write_bytes(key_file.path.read_bytes())
    with local_client(db) as client:
        info = client.get("/api/providers").json()["providers"]
        p = next(item for item in info if item["id"] == "qwen")
        assert p["source"] == "unreadable" and not p["configured"]
        assert client.app.state.catalog.resolve("openai", None).key == "new-local-test-value"
        assert client.delete(path_for("qwen")).status_code == 200
        assert not other.path.exists()
        assert configure(client, key=first)["source"] == "session"
        assert not key_file.path.exists()
        configure(client, key=first, remember=True)
        assert client.delete(path_for("openai")).status_code == 200
        assert not key_file.path.exists()
    assert first.encode() not in db.read_bytes()
    assert b"new-local-test-value" not in db.read_bytes()


def test_persistence_failure_never_downgrades_to_plaintext_or_loses_old_key(client, monkeypatch):
    configure(client)
    monkeypatch.setattr(KeyFile, "available", False)
    res = client.post(path_for("openai"), json={"key": "second-value", "remember": True})
    assert res.status_code == 422 and "second-value" not in res.text
    assert client.app.state.catalog.resolve("openai", None).key == "other-provider-credential"


@pytest.mark.parametrize("p,model", [(p, code) for p in PROVIDERS for code, _ in p.models])
def test_official_routes_tool_round_summary_and_history(db, p, model, monkeypatch):
    calls = []
    for name in KEY_NAMES:
        monkeypatch.setenv(name, "value-for-" + name)

    def responder(req):
        body = json.loads(req.content)
        calls.append((req, body))
        if len(calls) == 1:
            if p.id == "anthropic":
                return claude(
                    {"type": "thinking", "thinking": "private-meta"},
                    {"type": "tool_use", "id": "a", "name": "read_file", "input": {"file": FILES[0]}},
                    {"type": "tool_use", "id": "b", "name": "read_file", "input": {"file": FILES[1]}},
                    reason="tool_use",
                    tokens=60000,
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "private-meta",
                                "tool_calls": [
                                    call(1, "read_file", file=FILES[0]),
                                    call(2, "read_file", file=FILES[1]),
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 60000, "completion_tokens": 20},
                },
            )
        text = "压缩完成" if len(calls) == 2 else "已核实"
        if p.id == "anthropic":
            return claude({"type": "text", "text": text})
        return reply(text)

    with local_client(db, key=None, transport=httpx.MockTransport(responder)) as client:
        data = request_data(provider=p.id, model=model)
        path = create(client, data)
        a = await_run(client, path)
        assert len(calls) == 1 and "def parse_ranges" not in str(calls[0][1])
        approve(client, path, a)
        approve(client, path, await_run(client, path, revision=a["revision"]))
        run = await_run(client, path, "completed")
        assert run["provider"] == p.id and run["model"] == model
        assert run["answer"] == "已核实" and run["rounds"][1]["summary"] == "压缩完成"
        assert [r["kind"] for r in run["rounds"]] == ["analysis", "summary", "analysis"]
        assert all(r["usage"] for r in run["rounds"])
        assert "value-for-" not in str(run) and "private-meta" not in str(run)
        assert create(client, data) == path
        (head,) = client.get("/api/bootstrap").json()["runs"]
        assert head["provider"] == p.id and head["model"] == model
        assert client.get(path + "/events").json()[-1]["kind"] == "run.completed"
        assert len(calls) == 3
        for n, (req, body) in enumerate(calls):
            assert str(req.url) == p.url and body["model"] == model
            assert "value-for-" not in str(body) and "extra" not in str(body)
            assert "temperature" not in body
            assert ("tools" in body) == (n != 1)
            assert bool(body.get("stream")) == (n != 1)
            assert ("stream_options" in body) == (n != 1 and p.id in {"deepseek", "qwen", "openai"})
            if p.id == "anthropic":
                assert "authorization" not in req.headers
                assert req.headers["x-api-key"] == "value-for-" + p.env
                assert req.headers["anthropic-version"] == "2023-06-01"
                assert "system" in body and body["messages"][0]["role"] == "user"
                if n == 0:
                    assert body["tools"][2]["input_schema"]["required"] == ["file"]
                if n == 1:
                    user, assistant, results = body["messages"]
                    assert [t["type"] for t in assistant["content"]] == ["tool_use", "tool_use"]
                    assert [t.get("tool_use_id") for t in results["content"]] == ["a", "b", None]
                    assert results["content"][-1]["type"] == "text"
            else:
                assert req.headers["authorization"] == "Bearer value-for-" + p.env
                assert "x-api-key" not in req.headers
                assert body["messages"][0]["role"] == "system"
            if p.id == "openai":
                assert body["max_completion_tokens"] == (480 if n == 1 else 3072)
                assert not body["store"] and body["reasoning_effort"] == "none" and "max_tokens" not in body
            elif p.id == "kimi":
                assert body["max_tokens"] == 16000 and body["reasoning_effort"] == "low"
                assert "thinking" not in body
                if n == 1:
                    # Never reconstruct/normalize K3's assistant history on the wire.
                    original = body["messages"][2]
                    assert json.loads(original["tool_calls"][0]["function"]["arguments"]) == {
                        "file": FILES[0]
                    }
                    assert original["reasoning_content"] == "private-meta"
            else:
                assert body["max_tokens"] == (480 if n == 1 else 3072)
                if p.id == "qwen":
                    assert body["enable_thinking"] is False
                elif p.id in {"deepseek", "zhipu"}:
                    assert body["thinking"] == {"type": "disabled"}
            assert ("private-meta" in str(body)) == (p.id == "kimi" and n == 1)
        assert "def parse_ranges" in str(calls[1][1]) and "def parse_ranges" not in str(calls[2][1])
        assert "压缩完成" in str(calls[2][1])
    assert b"private-meta" not in db.read_bytes()


def test_override_and_restore_without_changing_or_disclosing_env(db, monkeypatch):
    from os import environ

    for name in KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    key = "current-process-credential"
    alternate = "different-local-credential"
    monkeypatch.setenv("OPENAI_API_KEY", key)
    sent = []

    def provider(req):
        sent.append(req)
        if len(sent) == 1:
            return httpx.Response(401, text=key)
        return reply("完成")

    with local_client(db, key=None, transport=httpx.MockTransport(provider)) as c:
        before = c.get("/api/providers").json()
        response = c.post(path_for("openai"), json={"key": alternate})
        assert response.status_code == 409
        assert c.delete(path_for("openai")).status_code == 409
        failed = create(c, request_data(provider="openai"))
        assert "HTTP 401" in await_run(c, failed, "failed")["error"]
        replace = c.post(path_for("openai"), json={"key": alternate, "override_environment": True})
        assert replace.status_code == 200
        p = next(p for p in replace.json()["providers"] if p["id"] == "openai")
        assert p["source"] == "session" and p["has_environment"]
        assert len(sent) == 1 and key not in replace.text and alternate not in replace.text
        assert c.post(path_for("qwen"), json={"key": key}).status_code == 422
        for secret in [key, alternate]:
            assert c.post("/api/runs", json=request_data(goal=secret, provider="openai")).status_code == 422
        retry = create(c, request_data(provider="openai"))
        await_run(c, retry, "completed")
        assert c.delete(path_for("openai")).json() == before
        new = create(c, request_data(provider="openai"))
        await_run(c, new, "completed")
        assert [req.headers["authorization"] for req in sent] == [
            "Bearer " + x for x in [key, alternate, key]
        ]
        assert environ["OPENAI_API_KEY"] == key
    for secret in [key, alternate]:
        assert secret.encode() not in db.read_bytes()


@pytest.mark.skipif(not KeyFile.available, reason="Requires Windows DPAPI")
def test_saved_override_survives_restart_and_restore_discards_only_workbench_key(db):
    other = "private-test-credential-for-workbench"
    with local_client(db) as c:
        before = c.get("/api/providers").json()
        response = c.post(
            path_for("deepseek"), json={"key": other, "override_environment": True, "remember": True}
        )
        assert response.status_code == 200
        assert KEY not in response.text and other not in response.text
    with local_client(db) as c:
        catalog = c.app.state.catalog
        assert catalog.resolve("deepseek", None).key == other and KEY in catalog.secrets
        assert c.delete(path_for("deepseek")).json() == before
        assert catalog.resolve("deepseek", None).key == KEY
    with local_client(db) as c:
        assert c.get("/api/providers").json() == before
        assert c.app.state.catalog.resolve("deepseek", None).key == KEY

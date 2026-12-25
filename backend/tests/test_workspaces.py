import io
import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest
from codepilot.tools import TaskFailure
from codepilot.workspaces import LocalProject
from conftest import approve, await_run, create, local_client, pending_endpoint, request_data
from test_provider import KEY, call, reply


def repo(tmp_path, name="示例工程"):
    root = tmp_path / name
    root.mkdir()
    for rel, text in {
        "src/Main.java": "package project;\nclass Main {}\n// only-user-code\n",
        "src/Other.java": "package project;\nclass Other {}\n",
        "README.md": "# demo",
        "private.pem": "sample",
        "secrets.json": "secret",
        "src/apikey.txt": "not shared",
        ".env": "fake",
        ".git/config.py": "ignored",
        "node_modules/library/index.js": "ignored",
        "config.yaml": "password: veryprivatevalue",
        "bad.txt": "nul\x00byte",
        "large.txt": "x" * 530000,
    }.items():
        f = root / rel
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text(text, encoding="utf-8")
    return root


def add(client, root):
    r = client.post("/api/workspaces", json={"path": str(root)})
    r.raise_for_status()
    return r.json()


def test_register_search_filter_and_history(tmp_path, db):
    root = repo(tmp_path)
    with local_client(db) as cli:
        ws = add(cli, root)
        assert ws["id"] == add(cli, root)["id"]
        other = add(cli, repo(tmp_path, "another"))
        assert other["id"] != ws["id"]
        endpoint = "/api/workspaces/" + ws["id"]
        catalog = cli.get(endpoint + "/files").json()
        assert sorted(f["path"] for f in catalog["files"]) == [
            "README.md",
            "bad.txt",
            "config.yaml",
            "src/Main.java",
            "src/Other.java",
        ]
        results = cli.post(endpoint + "/search", json={"query": "class"}).json()
        assert results["matches"] == [
            {"path": "src/Main.java", "lines": [2]},
            {"path": "src/Other.java", "lines": [2]},
        ]
        assert results["skipped"] == 2 and "only-user-code" not in str(results)
        assert (
            cli.post(endpoint + "/preview", json={"file": "src/Main.java", "start_line": 2})
            .json()["text"]
            .startswith("class Main")
        )
        for bad in [
            "../README.md",
            "C:/secret.py",
            r"src\Main.java",
            "config.yaml",
            "bad.txt",
            ".env",
            "secrets.json",
            "src/apikey.txt",
        ]:
            r = cli.post(endpoint + "/preview", json={"file": bad})
            assert r.status_code == 422 and "veryprivatevalue" not in r.text
        data = {**request_data(), "workspace_id": ws["id"], "selected_files": ["src/Main.java"]}
        path = create(cli, data)
        first = await_run(cli, path)
        assert first["workspace_id"] == ws["id"] and first["project"] == root.name
        assert cli.post("/api/runs", json={**data, "workspace_id": other["id"]}).status_code == 409
        assert cli.post("/api/runs", json={**data, "context": {"strategy": "full"}}).status_code == 409
        approve(cli, path, first)
        second = await_run(cli, path, revision=first["revision"])
        assert second["rounds"][0]["actions"][0]["result"] == "src/Main.java"
        approve(cli, path, second)
        final = await_run(cli, path, "completed")
        assert "src/Main.java 已读取" in final["answer"] and "class Other" not in str(final)
    with local_client(db) as cli:
        bootstrap = cli.get("/api/bootstrap").json()
        assert bootstrap["runs"][0]["workspace_id"] == ws["id"]
        assert bootstrap["workspaces"][0]["id"] == "practice" and len(bootstrap["workspaces"]) == 3
        assert cli.get(path).json() == final


def test_changed_file_and_new_file_not_accessible(tmp_path, client):
    root = repo(tmp_path)
    ws = add(client, root)
    doc = {**request_data(), "workspace_id": ws["id"]}
    for forbidden in ["../Main.java", str(root / "README.md"), ".env", "unknown.py"]:
        assert client.post("/api/runs", json={**doc, "selected_files": [forbidden]}).status_code == 422
    path = create(client, {**doc, "selected_files": ["src/Main.java"]})
    first = await_run(client, path)
    approve(client, path, first)
    second = await_run(client, path, revision=first["revision"])
    (root / "src/Main.java").write_text("replaced contents", encoding="utf-8")
    approve(client, path, second)
    run = await_run(client, path, "failed")
    assert "变化" in run["error"] and "replaced" not in str(run)


def test_linked_file_not_in_catalog(tmp_path):
    root = repo(tmp_path)
    (tmp_path / "external.py").write_text("test", encoding="utf-8")
    os.link(tmp_path / "external.py", root / "src/link.py")
    project = LocalProject(root, "test", "")
    assert "src/link.py" not in project.files
    (root / "new.py").write_text("new", encoding="utf-8")
    for rel in ("src/../../external.py", "src/link.py", "new.py", "src/Main.java:stream"):
        with pytest.raises(TaskFailure):
            project.plan("read_file", {"file": rel})


def test_search_after_rejection_and_private_workspace_boundary(db, tmp_path):
    root = repo(tmp_path)
    requests = []

    def provider(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return reply(
                calls=[call(1, "read_file", file="src/Main.java"), call(2, "search_code", query="class")]
            )
        if len(requests) == 2:
            return reply(calls=[call(3, "read_file", file="src/Other.java", start_line=2, end_line=2)])
        return reply("已查看授权片段。")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as cli:
        ws = add(cli, root)
        path = create(cli, {**request_data("deepseek"), "workspace_id": ws["id"]})
        first = await_run(cli, path)
        assert "src/Main.java" not in str(requests[0]) and "README.md" not in str(requests[0])
        cli.post(
            pending_endpoint(path, first), json={"allow": False, "feedback": "跳过主文件"}
        ).raise_for_status()
        second = await_run(cli, path, revision=first["revision"])
        approve(cli, path, second)
        third = await_run(cli, path, revision=second["revision"])
        search = third["rounds"][0]["actions"][1]
        assert "Other.java" in search["result"] and "Main.java" not in search["result"]
        approve(cli, path, third)
        final = await_run(cli, path, "completed")
        assert final["rounds"][1]["actions"][0]["result"] == "class Other {}"
        assert "class Other" in str(requests) and "package project" not in str(requests)
        assert "class Main" not in str(requests) and "only-user-code" not in str(requests)
        assert str(root) not in str(requests) and root.name not in str(requests)
        assert "start_line" in str(requests[-1]["messages"])


def test_invalid_workspace_paths_and_cross_origin(client, tmp_path):
    for name in [
        "..",
        ".",
        "\\\\server\\share",
        str(tmp_path.anchor),
        str(Path.home()),
        str(tmp_path / "nonexistent"),
    ]:
        assert client.post("/api/workspaces", json={"path": name}).status_code == 422
    assert (
        client.post(
            "/api/workspaces", json={"path": str(tmp_path)}, headers={"origin": "https://example.com"}
        ).status_code
        == 403
    )
    assert client.post("/api/runs", json={**request_data(), "workspace_id": "a" * 32}).status_code == 404
    assert client.post("/api/runs", json={**request_data(), "workspace_id": "../repo"}).status_code == 422


def test_github_text_snapshot_has_no_credentials_or_path_traversal(db):
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w") as archive:
        archive.writestr("repo-head/src/Demo.java", "class Demo {}")
        archive.writestr("repo-head/../outside.py", "bad")
        archive.writestr("repo-head/.env", "bad")
        archive.writestr("repo-head/a_b.py", "bad")
        archive.writestr("repo-head/hidden.py", "password = 'privatepassword'")
    # ZipFile's Windows writer normalizes slashes. Supply a literal backslash on the wire.
    archive_bytes = memory.getvalue().replace(b"repo-head/a_b.py", b"repo-head/a\\b.py")
    requests = []

    def github(req):
        requests.append(req)
        assert str(req.url) == "https://codeload.github.com/test/Project/zip/HEAD"
        assert "Authorization" not in req.headers
        return httpx.Response(200, content=archive_bytes)

    with local_client(db, key=KEY, source_transport=httpx.MockTransport(github)) as cli:
        for invalid in [
            "http://github.com/org/project",
            "https://github.com@other.invalid/a/b",
            "https://github.com/a/b/tree/main",
            "file:///tmp/f",
            "https://example.org/xx",
        ]:
            assert cli.post("/api/workspaces/github", json={"path": invalid}).status_code == 422
        assert not requests
        ws = cli.post("/api/workspaces/github", json={"path": "https://github.com/test/Project.git"}).json()
        assert ws["kind"] == "github" and len(requests) == 1
        files = cli.get("/api/workspaces/" + ws["id"] + "/files").json()
        assert files["files"] == [{"path": "src/Demo.java", "size": 13}]
        assert not list(db.parent.rglob("outside.py"))


def test_preview_never_skips_blank_or_partial_lines(client, tmp_path):
    root = repo(tmp_path)
    (root / "pages.py").write_text(
        "\n" + "x" * 7900 + "\n" + "y" * 300 + "\n" + "z" * 8100 + "\n\n", encoding="utf-8"
    )
    ws = add(client, root)
    endpoint = "/api/workspaces/" + ws["id"] + "/preview"

    def page(start):
        result = client.post(endpoint, json={"file": "pages.py", "start_line": start})
        result.raise_for_status()
        return result.json()

    one = page(1)
    assert one["text"] == "\n" + "x" * 7900 and one["end"] == 2 and not one["clipped"]
    two = page(one["end"] + 1)
    assert two["text"] == "y" * 300 and two["end"] == 3 and not two["clipped"]
    three = page(two["end"] + 1)
    assert three["clipped"] and len(three["text"]) == 8000 and three["end"] == 4
    four = page(three["end"] + 1)
    assert four["text"] == "" and four["end"] == four["total"] == 5
    path = create(client, {**request_data(), "workspace_id": ws["id"], "selected_files": ["pages.py"]})
    first = await_run(client, path)
    approve(client, path, first)
    approve(client, path, await_run(client, path, revision=first["revision"]))
    run = await_run(client, path, "completed")
    assert "第 2 行" in run["rounds"][1]["actions"][0]["warning"]


def test_rejected_query_is_blocked_even_if_case_changes(db, tmp_path):
    root = repo(tmp_path)
    payloads = []

    def provider(req):
        payloads.append(json.loads(req.content))
        if len(payloads) == 1:
            return reply(calls=[call(1, "search_code", query="class Main")])
        if len(payloads) == 2:
            return reply(calls=[call(2, "search_code", query="CLASS MAIN")])
        return reply("没有读取")

    with local_client(db, key=KEY, transport=httpx.MockTransport(provider)) as cli:
        ws = add(cli, root)
        path = create(cli, {**request_data("deepseek"), "workspace_id": ws["id"]})
        cli.post(pending_endpoint(path, await_run(cli, path)), json={"allow": False}).raise_for_status()
        run = await_run(cli, path, "completed")
        assert run["rounds"][1]["actions"][0]["status"] == "rejected"
        assert all("src/Main.java" not in str(payload) for payload in payloads)

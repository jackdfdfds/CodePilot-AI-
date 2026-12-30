"""Local indexing tests. The tiny encoder is only for cache, failure and scoping assertions."""

import io
import json
import os
import sqlite3
import subprocess
import zipfile
from contextlib import closing
from pathlib import Path
from threading import Event

import httpx
import pytest
from codepilot import retrieval
from codepilot.chunks import MAX_SPAN, split, tokens
from codepilot.patches import EditProject
from codepilot.retrieval import SearchIndex
from codepilot.schema import Action
from codepilot.tools import TaskFailure, ToolHint
from codepilot.workspaces import LocalProject
from conftest import await_run, create, local_client, pending_endpoint, request_data
from test_patches import ADDED, decision, prepare, submit
from test_provider import call, reply
from test_workspaces import add, repo


class Encoder:
    dimension = 2
    version = "simulation-A"

    def __init__(self):
        self.inputs = []

    def encode(self, texts):
        self.inputs.extend(texts)
        return [[1.0, 0.1] if "needle" in s else [0.2, 1.0] for s in texts]


@pytest.fixture
def index(tmp_path):
    service = SearchIndex(tmp_path / "state", encoder=Encoder())
    try:
        yield service
    finally:
        service.close()


def view(root, selected=None):
    return LocalProject(root, root.name, "", selected=selected)


def put(root, file, text):
    path = root / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


def test_disjoint_python_regions_and_reader_coordinates(tmp_path):
    root = tmp_path / "repo"
    text = (
        "# 说明\r\n\r\n@register\r\nclass 任务:\r\n    limit = 1\r\n\r\n"
        "    @decorate(1)\r\n    async def runTask(self):\r\n        def inner():\r\n"
        "            return '中文'\r\n\r\n        return inner()\r\n\r\n"
        "def main():\r\n" + "    step()\r\n" * 190 + "\r\nmain()\r\n"
    )
    put(root, "jobs.py", text)
    project = view(root)
    chunks = list(split("jobs.py", text.splitlines()))
    assert [(c.symbol, c.start, c.end) for c in chunks[:5]] == [
        ("", 1, 1),
        ("任务", 3, 5),
        ("任务.runTask", 7, 8),
        ("任务.runTask.inner", 9, 10),
        ("任务.runTask", 12, 12),
    ]
    assert chunks[-1].symbol == "" and chunks[-1].start == 206
    assert sum(c.symbol == "main" for c in chunks) == 3
    seen = set()
    for c in chunks:
        op = project.plan("read_file", dict(file="jobs.py", start_line=c.start, end_line=c.end))
        assert project.observe(op) == c.text
        assert c.end - c.start < MAX_SPAN
        assert not seen.intersection(range(c.start, c.end + 1))
        seen.update(range(c.start, c.end + 1))
    assert all(i in seen for i, s in enumerate(text.splitlines(), 1) if s.strip())


@pytest.mark.parametrize("name", ["a.py", "a.ts", "文档.md"])
def test_fallback_uses_reader_lines(name):
    lines = ["", "def missing(:", "", "  中文"] + ["foo"] * 80
    chunks = list(split(name, lines))
    assert len(chunks) == 2 and not any(c.symbol for c in chunks)
    assert chunks[0].start == 2 and chunks[-1].end == len(lines)


def test_identifier_and_short_cjk_terms(index, tmp_path):
    assert {"parse_http", "parse", "http", "xmlparser", "xml", "parser", "区间"} <= set(
        tokens("parse_http XMLParser 解析区间结束")
    )
    root = tmp_path / "repo"
    put(root, "pkg/demo.ts", "const getHTTPStatus = 42 // 解析区间结束值")
    put(root, "pkg/foo.py", "def lookup_item():\n    return 1")
    for query in ["区间", "结束值", "HTTP", "getHTTPStatus", "lookup_item", "lookup", '") OR * -- 区间']:
        result = index.search(view(root), query, mode="bm25")
        assert result["matches"] and result["engine"] == "bm25"
    assert index.search(view(root), "**", mode="bm25")["matches"] == []


def test_content_reuse_line_moves_rename_delete_and_model_switch(index, tmp_path, monkeypatch):
    root = tmp_path / "src"
    text = "def first():\n    pass\n\ndef needle():\n    return 42\n"
    f = put(root, "mod.py", text)
    put(root, "other.py", "def other(): pass")
    first = index.search(view(root), "needle")
    assert (first["engine"], first["updated"], first["embedded"]) == ("hybrid", 2, 3)
    assert first["matches"][0]["start"] == 4
    encoder = index.vectors.override
    encoder.inputs.clear()
    with monkeypatch.context() as m:
        m.setattr(retrieval, "split", lambda *a: pytest.fail("unchanged source rechunked"))
        second = index.search(view(root), "needle")
    assert not encoder.inputs and second["updated"] == second["embedded"] == 0
    assert second["matches"] == first["matches"]
    f.write_bytes(text.replace("\ndef needle", "\n\n\ndef needle").encode())
    moved = index.search(view(root), "needle")
    assert moved["updated"] == 1 and moved["embedded"] == 0 and moved["matches"][0]["start"] == 6
    f = f.rename(root / "renamed.py")
    renamed = index.search(view(root), "needle")
    assert renamed["updated"] == 2 and renamed["embedded"] == 2
    assert {i["path"] for i in renamed["matches"]} == {"renamed.py", "other.py"}
    encoder.version = "simulation-B"
    assert index.search(view(root), "needle")["embedded"] == 3
    f.unlink()
    result = index.search(view(root), "needle")
    assert result["updated"] == 1 and all(m["path"] == "other.py" for m in result["matches"])
    assert not index.search(view(root), "needle", mode="bm25")["matches"]


def test_same_size_same_mtime_and_stale_agent_read(index, tmp_path):
    root = tmp_path / "app"
    f = put(root, "main.py", "def needle(): pass")
    project = view(root)
    project.search_index = index
    op = project.plan("search_code", dict(mode="smart", query="needle"))
    assert "needle" in project.observe(op)
    saved = f.stat()
    f.write_bytes(b"def widget(): pass")
    os.utime(f, ns=(saved.st_atime_ns, saved.st_mtime_ns))
    with pytest.raises(TaskFailure, match="变化"):
        project.observe(project.plan("read_file", {"file": "main.py"}))
    assert not index.search(view(root), "needle", mode="bm25")["matches"]
    assert index.search(view(root), "widget")["matches"][0]["symbol"] == "widget"


def test_selected_scope_before_ranking_denials_and_same_names(index, tmp_path):
    a, b = tmp_path / "one", tmp_path / "two"
    for n in range(43):
        put(a, f"hidden/{n}.py", f"def needle{n}(): return 'needle'")
    put(a, "pkg/a.py", "def visible(): return 'needle'")
    put(a, "pkg-old/a.py", "def private(): return 'needle'")
    put(b, "pkg/a.py", "def somethingElse(): pass")
    assert index.search(view(a), "needle")["chunks"] == 45
    for mode in ("bm25", "vector", "hybrid"):
        limited = index.search(view(a), "needle", path="pkg", mode=mode)
        assert [hit["symbol"] for hit in limited["matches"]] == ["visible"]
        scoped = view(a, ["pkg/"])
        assert index.search(scoped, "needle", mode=mode)["matches"] == limited["matches"]
        scoped.exclude("pkg/a.py")
        assert not index.search(scoped, "needle", mode=mode)["matches"]
    assert index.search(view(a), "needle")["updated"] == 0
    assert index.search(view(b), "needle")["matches"][0]["symbol"] == "somethingElse"
    assert not index.search(view(b), "needle", mode="bm25")["matches"]
    with pytest.raises(TaskFailure):
        view(a, ["pkg/"]).plan("search_code", {"mode": "smart", "path": "hidden/", "query": "needle"})


def test_sensitive_files_links_and_recheck_after_retrieval(index, tmp_path, monkeypatch):
    root = repo(tmp_path)
    f = root / "src/Main.java"
    assert index.search(view(root), "class")["skipped"] == 2
    assert "veryprivatevalue" not in str(index.vectors.override.inputs)
    original = index.vectors.rank

    def change(*args):
        result = original(*args)
        os.link(f, tmp_path / "linked.java")
        return result

    monkeypatch.setattr(index.vectors, "rank", change)
    result = index.search(view(root), "class")
    assert result["limited"] and "Main.java" not in str(result)
    assert all(
        "Main.java" not in h["path"] for h in index.search(view(root), "class", mode="bm25")["matches"]
    )


def test_warm_restart_missing_points_and_rebuild(index, tmp_path):
    root = tmp_path / "app"
    put(root, "cache.py", "def needle(): pass")
    result = index.search(view(root), "needle")
    assert result["embedded"] == 1
    index.close()
    other = SearchIndex(tmp_path / "state", encoder=Encoder())
    try:
        resumed = other.search(view(root), "needle")
        assert resumed["updated"] == resumed["embedded"] == 0 and resumed["matches"] == result["matches"]
        client = other.vectors.client
        client.delete_collection(client.get_collections().collections[0].name)
        assert other.search(view(root), "needle")["embedded"] == 1
        db = next(other.folder.glob("*.sqlite3"))
        db.write_bytes(b"invalid database" * 30)
        recovered = other.search(view(root), "needle")
        assert recovered["updated"] == 1 and recovered["matches"] == result["matches"]
    finally:
        other.close()


def test_transaction_failure_and_vector_fallback(index, tmp_path, monkeypatch):
    root = tmp_path / "app"
    put(root, "a.py", "def before(): pass")
    index.search(view(root), "before")
    put(root, "a.py", "def after(): pass")
    original = retrieval._sync_file

    def interrupt(*args):
        original(*args)
        raise sqlite3.OperationalError("simulated interruption")

    with monkeypatch.context() as m:
        m.setattr(retrieval, "_sync_file", interrupt)
        result = index.search(view(root), "after")
        assert result["engine"] == "exact" and result["warning"] and result["matches"][0]["lines"] == [1]
    with closing(sqlite3.connect(next(index.folder.glob("*.sqlite3")))) as db:
        assert db.execute("SELECT symbol FROM chunks").fetchall() == [("before",)]

    def broken(*args):
        raise RuntimeError("never expose this path")

    monkeypatch.setattr(index.vectors, "rank", broken)
    recovered = index.search(view(root), "after")
    assert recovered["engine"] == "bm25" and "关键词" in recovered["warning"]
    assert "never expose" not in str(recovered) and recovered["matches"][0]["symbol"] == "after"


def test_semantic_results_are_not_reads_or_patch_permissions(index, tmp_path):
    root = tmp_path / "app"
    put(root, "module.py", "def applyFee(): return 117")
    project = EditProject(root, "app", "")
    project.search_index = index
    action = project.plan("search_code", {"mode": "smart", "query": "applyFee"})
    result = project.observe(action)
    assert "applyFee" in result and "117" not in result and not project.seen and not project.originals
    with pytest.raises(ToolHint, match="read_file"):
        project.plan(
            "propose_patch",
            {
                "summary": "adjust",
                "changes": [
                    {"file": "module.py", "operation": "replace", "old_text": "117", "new_text": "119"}
                ],
            },
        )
    second = project.plan("search_code", {"mode": "smart", "query": "applyFee"})
    project.observe(second)
    assert second.report == action.report
    exact = project.plan("search_code", {"query": "applyFee"})
    project.observe(exact)
    assert exact.report.target != action.report.target
    assert Action.model_validate(exact.model_dump(exclude={"mode"})).mode == "exact"
    for mode in ([], None, True, "vector"):
        with pytest.raises(ToolHint):
            project.plan("search_code", {"mode": mode, "query": "applyFee"})


def test_no_model_local_api_fallback_and_stale_preview(db, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEPILOT_BGE_DIR", str(tmp_path / "absent"))
    with local_client(db, key="", offline=True) as cli:
        root = repo(tmp_path)
        endpoint = "/api/workspaces/" + add(cli, root)["id"]

        def smart(**opts):
            return cli.post(endpoint + "/search", json={"query": "class", "mode": "smart", **opts})

        assert smart(selected_files=["../bad"]).status_code == 422
        assert smart(mode="bad").status_code == 422
        data = smart(selected_files=["src/Main.java"]).json()
        assert data["engine"] == "bm25" and data["warning"] and data["scanned"] == 1
        (hit,) = data["matches"]
        payload = dict(file=hit["path"], version=hit["version"], whole=True)
        assert cli.post(endpoint + "/preview", json=payload).is_success
        put(root, hit["path"], "\nclass Main {}")
        assert cli.post(endpoint + "/preview", json=payload).status_code == 409
        assert smart(selected_files=["src/Main.java"]).json()["matches"][0]["start"] == 2


def test_github_snapshot_smart_read_only(db, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEPILOT_BGE_DIR", str(tmp_path / "none"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("repo-main/pkg/reader.py", "def loadItems(): pass")
    with local_client(
        db, source_transport=httpx.MockTransport(lambda _: httpx.Response(200, content=buf.getvalue()))
    ) as cli:
        ws = cli.post("/api/workspaces/github", json={"path": "https://github.com/test/Project"}).json()
        response = cli.post(
            "/api/workspaces/" + ws["id"] + "/search", json={"mode": "smart", "query": "loadItems"}
        )
        assert response.json()["matches"][0]["symbol"] == "loadItems"
        assert (
            cli.post("/api/runs", json=request_data(workspace_id=ws["id"], intent="edit")).status_code == 422
        )


def test_apply_revert_refresh_smart_cache(client):
    prepare(client)
    client.app.state.search_index.vectors.override = Encoder()
    path, run = submit(client)

    def matches():
        url = "/api/workspaces/" + run["workspace_id"] + "/search"
        return [
            m["path"]
            for m in client.post(url, json={"mode": "smart", "query": "test_inclusive_range"}).json()[
                "matches"
            ]
        ]

    assert ADDED not in matches()
    applied = decision(client, path, run, "apply").json()
    assert ADDED in matches()
    decision(client, path, applied, "revert").raise_for_status()
    assert ADDED not in matches()


@pytest.mark.parametrize("intent", ["ask", "edit"])
def test_smart_provider_contract_no_read_no_citation(db, intent):
    sent = []

    def provider(req):
        body = json.loads(req.content)
        sent.append(body)
        if len(sent) == 1:
            return reply(calls=[call(1, "search_code", mode="smart", query="parse_ranges")])
        return reply("见 " + chr(96) + "range_parser.py:1" + chr(96) + "。")

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        cli.app.state.search_index.vectors.override = Encoder()
        path = create(cli, request_data(allow_project=True, intent=intent))
        run = await_run(cli, path, "completed")
        assert run["unverified_citations"] == 1 and ":1" not in run["answer"]
        op = run["rounds"][0]["actions"][0]
        assert op["mode"] == "smart" and op["scoped"] and op["status"] == "done"
        msgs = sent[1]["messages"]
        if intent == "edit":
            assert msgs[-1]["role"] == "user" and "含本次还剩 3 次请求" in msgs[-1]["content"]
            msgs = msgs[:-1]
        assert [msg["role"] for msg in msgs[-2:]] == ["assistant", "tool"]
        tool = msgs[-2]["tool_calls"][0]
        assert msgs[-1]["tool_call_id"] == tool["id"]
        assert json.loads(tool["function"]["arguments"])["mode"] == "smart"
        assert "smart" in msgs[0]["content"] and json.loads(msgs[-1]["content"])["mode"] == "smart"
        assert "return list" not in str(sent)
    with local_client(db) as cli:
        assert cli.get(path).json() == run


def test_rejected_file_cannot_reappear_through_warm_search(db):
    calls = []

    def provider(req):
        calls.append(json.loads(req.content))
        if len(calls) == 1:
            return reply(calls=[call(1, "read_file", file="range_parser.py")])
        if len(calls) == 2:
            return reply(calls=[call(2, "search_code", query="parse_ranges", mode="smart")])
        return reply("已排除拒绝的实现。")

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        cli.app.state.search_index.vectors.override = Encoder()
        path = create(cli)
        first = await_run(cli, path)
        base = "/api/workspaces/" + first["workspace_id"]
        assert (
            cli.post(base + "/search", json=dict(query="parse_ranges", mode="smart")).json()["embedded"] > 0
        )
        cli.post(pending_endpoint(path, first), json={"allow": False}).raise_for_status()
        second = await_run(cli, path, revision=first["revision"])
        cli.post(pending_endpoint(path, second), json={"allow": True}).raise_for_status()
        result = await_run(cli, path, "completed")["rounds"][1]["actions"][0]["result"]
        assert "test_range_parser.py" in result and not any(
            s.startswith("range_parser.py") for s in result.splitlines()
        )


def test_cancellation_does_not_wait_for_embedding_or_publish_an_answer(db):
    started, release = Event(), Event()

    def provider(req):
        return reply(calls=[call(1, "search_code", mode="smart", query="parse_ranges")])

    class Slow(Encoder):
        def encode(self, texts):
            started.set()
            assert release.wait(6)
            return super().encode(texts)

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        cli.app.state.search_index.vectors.override = Slow()
        path = create(cli, request_data(allow_project=True))
        try:
            assert started.wait(5)
            assert cli.post(path + "/cancel", json={}).json()["status"] == "cancelled"
            assert not release.is_set()
        finally:
            release.set()
        with cli.app.state.search_index.lock:
            assert cli.get(path).json()["status"] == "cancelled"


def test_flow_from_search_to_reads_and_citations(client):
    with zipfile.ZipFile(Path(__file__).parents[1] / "bench" / "corpus.zip") as archive:
        for key in archive.namelist():
            if key.startswith("sample/"):
                put(client.test_root, key.split("/", 1)[1], archive.read(key).decode())
    client.app.state.search_index.vectors.override = Encoder()
    path = create(client, request_data(allow_project=True, goal="区间结束值在哪里处理，哪些测试覆盖它？"))
    run = await_run(client, path, "completed")
    assert run["unverified_citations"] == 0
    assert all(
        s in run["answer"]
        for s in (
            "右端点",
            "单点区间",
            "range_parser.py:15",
            "test_range_parser.py:10-11",
            "test_range_parser.py:13-14",
        )
    )
    assert [op["tool"] for r in run["rounds"] for op in r["actions"]] == [
        "search_code",
        "read_file",
        "read_file",
    ]


def test_last_source_removed_returns_an_empty_result(client):
    root = client.test_root
    file = put(root, "only.py", "def needle(): pass")
    url = "/api/workspaces/" + add(client, root)["id"] + "/search"
    client.app.state.search_index.vectors.override = Encoder()
    request = dict(mode="smart", query="needle")
    assert client.post(url, json=request).json()["matches"]
    file.unlink()
    result = client.post(url, json=request).json()
    assert result["matches"] == [] and result["updated"] == 1 and result["scanned"] == 0


def test_test_expansion_selects_calls_and_assertions_not_imports(index, tmp_path):
    root = tmp_path / "library"
    put(root, "billing.py", "def compute_total(items):\n    return sum(items)")
    put(
        root,
        "test_billing.py",
        "from billing import compute_total\n\ndef test_value():\n    assert compute_total([2,3]) == 5\n",
    )
    put(root, "test_import.py", "from billing import compute_total")
    result = index.search(view(root), "compute_total 有哪些测试")
    assert [m["symbol"] for m in result["matches"]][:2] == ["compute_total", "test_value"]
    assert result["matches"][1]["start"] == 3
    assert result["matches"][1]["end"] == 4


def test_search_then_modify_requires_approved_source_and_leaves_original_untouched(db):
    requests = []

    def provider(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return reply(calls=[call(1, "search_code", mode="smart", query="new_cost")])
        if len(requests) == 2:
            return reply(calls=[call(2, "read_file", file="price.py", start_line=1, end_line=2)])
        return reply(
            calls=[
                call(
                    3,
                    "propose_patch",
                    summary="调整计费",
                    changes=[
                        dict(operation="replace", file="price.py", old_text="return 23", new_text="return 24")
                    ],
                )
            ]
        )

    with local_client(db, transport=httpx.MockTransport(provider)) as cli:
        file = put(cli.test_root, "price.py", "def new_cost():\n    return 23")
        cli.app.state.search_index.vectors.override = Encoder()
        url = create(cli, request_data(intent="edit", selected_files=["price.py"], allow_selected=True))
        run = await_run(cli, url, "completed")
        assert run["patch"]["status"] == "pending" and file.read_bytes().endswith(b"23")
        assert "return 23" not in str(requests[1]) and "L2|    return 23" in str(requests[2])
        assert len(requests) == 3 and run["max_calls"] == 4


def test_calls_across_two_files_keep_the_top_three_and_find_shared_helper(index, tmp_path):
    root = tmp_path / "source"
    put(root, "service.py", "def open_order(): return fetch_order()\ndef open_item(): return fetch_item()")
    put(root, "orders.py", "def fetch_order(): return connect_store()")
    put(root, "items.py", "def fetch_item(): return connect_store()")
    put(root, "io.py", "def connect_store(): return 1")
    result = index.search(view(root), "open_order open_item 调用流程")
    assert {"open_order", "open_item", "connect_store"} <= {hit["symbol"] for hit in result["matches"]}


def test_switching_branches_retires_old_paths_and_symbols(index, tmp_path):
    # All refs, source files and objects are inside a new disposable repository.
    root = tmp_path / "branches"
    root.mkdir()

    def git(*args):
        subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "-c",
                "user.name=Local QA",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=" + str(root / "no-hooks"),
                *args,
            ],
            check=True,
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
            capture_output=True,
        )

    git("init", "-b", "first")
    assert (root / ".git").is_dir()
    original = put(root, "first.py", "def original_value(): pass\n")
    git("add", "first.py")
    git("commit", "-m", "Initial fixture")
    assert index.search(view(root), "original_value")["matches"][0]["path"] == "first.py"
    git("switch", "-c", "second")
    original.rename(root / "second.py")
    put(root, "second.py", "def changed_value(): pass\n")
    git("add", "first.py", "second.py")
    git("commit", "-m", "Updated fixture")
    # 'value' is a shared token. Only current paths and symbols may still match it.
    hits = index.search(view(root), "original_value", mode="bm25")["matches"]
    assert [(h["path"], h["symbol"]) for h in hits] == [("second.py", "changed_value")]
    assert index.search(view(root), "original", mode="bm25")["matches"] == []
    assert index.search(view(root), "changed_value")["matches"][0]["path"] == "second.py"
    git("switch", "first")
    assert index.search(view(root), "original_value")["matches"][0]["path"] == "first.py"
    hits = index.search(view(root), "changed_value", mode="bm25")["matches"]
    assert [(h["path"], h["symbol"]) for h in hits] == [("first.py", "original_value")]
    assert index.search(view(root), "changed", mode="bm25")["matches"] == []

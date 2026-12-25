"""Regression tests for inspecting a nested folder without relaxing filesystem boundaries."""

import json
import os

import httpx
import pytest
from codepilot.tools import TaskFailure
from codepilot.workspaces import LocalProject
from conftest import await_run, create, local_client, register_project, request_data
from test_provider import call, reply

FOLDER = "code/search_service/"


def populate(root):
    (root / FOLDER).mkdir(parents=True)
    for i in range(14):
        (root / FOLDER / f"part{i}.py").write_text("def demo():\n" + "    pass\n" * 305, encoding="utf-8")
    (root / "code/search_service_old").mkdir()
    (root / "code/search_service_old/private.py").write_text("def demo(): pass", encoding="utf-8")


def test_directory_selection_and_preference(tmp_path):
    populate(tmp_path)
    for n in range(192):
        (tmp_path / f"readme{n}.txt").write_text("not in the folder", encoding="utf-8")
    project = LocalProject(tmp_path, tmp_path.name, "")
    assert FOLDER not in project.observe(project.plan("list_files", {}))
    project.prioritize(FOLDER + " 看看这一块")
    assert project.observe(project.plan("list_files", {})).startswith(FOLDER)
    for value in [FOLDER, "./" + FOLDER, FOLDER.replace("/", "\\"), tmp_path.name + "/" + FOLDER]:
        action = project.plan("list_files", {"path": value})
        names = project.observe(action).splitlines()
        assert len(names) == 14 and all(n.startswith(FOLDER) for n in names)
    search = project.plan("search_code", {"query": "demo", "path": FOLDER})
    assert "已检查 14 个文件" in project.observe(search)
    assert "_old" not in project.observe(search)
    assert project.plan("read_file", {"file": FOLDER}).tool == "list_files"
    for name in ["../code", "code/../../other", ".env", "C:\\temp", "/tmp", "//remote/share"]:
        with pytest.raises(TaskFailure):
            project.plan("list_files", {"path": name})


def test_directory_attachment_scoped_to_existing_files_no_sibling(client):
    wid = register_project(client)
    populate(client.test_root)
    for choice in [["missing/"], ["code/../"], ["code/search_service"], ["code/", "code/"], ["/"]]:
        r = client.post(
            "/api/runs", json=request_data(workspace_id=wid, selected_files=choice, allow_selected=True)
        )
        assert r.status_code == 422
    data = request_data(
        workspace_id=wid, goal=FOLDER + " 看看这一块", selected_files=[FOLDER], allow_selected=True
    )
    result = await_run(client, create(client, data), "completed")
    names = result["rounds"][0]["actions"][0]["result"].splitlines()
    assert len(names) == 14 and all(n.startswith(FOLDER) for n in names)
    assert "_old" not in str(result) and result["selected_files"] == [FOLDER]
    assert all(a["scoped"] for s in result["rounds"] for a in s["actions"])


def test_long_reads_missing_paths_and_parallel_results_recover(db):
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return reply(calls=[call(1, "list_files", path=FOLDER)])
        if len(requests) == 2:
            return reply(
                calls=[
                    call(2, "read_file", file=FOLDER + "part1.py", start_line=0, end_line=9999),
                    call(3, "read_file", file=FOLDER + "typo.py"),
                    call(4, "read_file", path="./" + FOLDER + "part2.py", start_line="161", end_line="306"),
                ]
            )
        return reply("已分析可用文件。")

    with local_client(db, transport=httpx.MockTransport(respond)) as client:
        wid = register_project(client)
        populate(client.test_root)
        data = request_data(workspace_id=wid, goal=FOLDER + " 看看这一块", allow_project=True)
        path = create(client, data)
        result = await_run(client, path, "completed")
        assert result["allow_project"] and result["answer"] == "已分析可用文件。"
        assert not any(e["kind"] == "action.waiting" for e in client.get(path + "/events").json())
        one, bad, two = result["rounds"][1]["actions"]
        assert one["start_line"] == 1 and one["end_line"] == 160 and "161" in one["warning"]
        assert len(one["result"].splitlines()) == 160
        assert bad["status"] == "failed" and not bad["result"] and "list_files" in bad["warning"]
        assert two["start_line"] == 161 and two["status"] == "done"
        assert requests[1]["messages"][2]["tool_calls"][0]["function"]["name"] == "list_files"
        assert '"path"' in requests[1]["messages"][2]["tool_calls"][0]["function"]["arguments"]
        results = [json.loads(m["content"]) for m in requests[2]["messages"] if m["role"] == "tool"]
        assert [r["status"] for r in results] == ["done", "done", "failed", "done"]
        assert "_old" not in str(results)
        assert client.post("/api/runs", json={**data, "allow_project": False}).status_code == 409
        assert client.post("/api/runs", json={**data, "selected_files": [FOLDER]}).status_code == 422


def test_whole_document_is_local_only(client):
    wid = register_project(client)
    text = "# My title\n\n" + ("paragraph with unicode 汉字\n" * 420) + "\n## Tail\n"
    (client.test_root / "guide.markdown").write_text(text, encoding="utf-8")
    api = f"/api/workspaces/{wid}/preview"
    normal = client.post(api, json={"file": "guide.markdown"}).json()
    assert normal["end"] == 160 and "Tail" not in normal["text"]
    whole = client.post(api, json={"file": "guide.markdown", "whole": True}).json()
    assert whole["end"] == whole["total"] and "## Tail" in whole["text"]
    assert not client.get("/api/bootstrap").json()["runs"]
    (client.test_root / "bad.txt").write_text("password = 'placeholder012345'", encoding="utf-8")
    for name in ["../outside", ".env", "bad.txt"]:
        assert client.post(api, json={"file": name, "whole": True}).status_code == 422


def test_directory_relative_names_and_invalid_tool_arguments(db):
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            malformed = call(1, "search_code")
            malformed["function"]["arguments"] = '{"query":'
            return reply(
                calls=[
                    malformed,
                    call(2, "read_file", file="part11.py"),
                    call(3, "read_file", file=["wrong"]),
                ]
            )
        return reply("已检查所选目录。")

    with local_client(db, transport=httpx.MockTransport(respond)) as client:
        wid = register_project(client)
        populate(client.test_root)
        data = request_data(workspace_id=wid, selected_files=[FOLDER], allow_selected=True)
        run = await_run(client, create(client, data), "completed")
        malformed, valid, invalid = run["rounds"][0]["actions"]
        assert malformed["status"] == invalid["status"] == "failed"
        assert valid["file"] == FOLDER + "part11.py" and valid["result"].startswith("def demo")
        assert "wrong" not in str(requests[1]) and "wrong" not in str(run)
        assert "private.py" not in str(run) and "private.py" not in str(requests)


def test_document_image_is_local_and_excluded_from_agent_catalog(client):
    wid = register_project(client)
    root = client.test_root
    folder = root / "media"
    folder.mkdir()
    image = b"\x89PNG\r\n\x1a\nsample"
    (folder / "diagram.png").write_bytes(image)
    (folder / "fake.jpg").write_bytes(b"not a JPEG")
    (folder / "wide.png").write_bytes(image + b"0" * (4 * 1024 * 1024))
    (folder / "private_key.png").write_bytes(image)
    (root.parent / "outside.png").write_bytes(image)
    os.link(root.parent / "outside.png", folder / "copy.png")
    api = f"/api/workspaces/{wid}"
    r = client.get(api + "/image", params={"file": "media/diagram.png"})
    assert r.status_code == 200 and r.content == image and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    for path in [
        "../outside.png",
        "media/../../outside.png",
        ".git/chart.png",
        "media/copy.png",
        "media/fake.jpg",
        "media/wide.png",
        "media/private_key.png",
        "media/icon.svg",
        "https://example.invalid/img.png",
        "range_parser.py",
        "C:/image.png",
        r"media\diagram.png",
    ]:
        assert client.get(api + "/image", params={"file": path}).status_code == 404
    assert (
        client.get(
            api + "/image", params={"file": "media/diagram.png"}, headers={"sec-fetch-site": "cross-site"}
        ).status_code
        == 403
    )
    assert "diagram.png" not in client.get(api + "/files").text
    assert client.post(api + "/preview", json={"file": "media/diagram.png", "whole": True}).status_code == 422
    project = LocalProject(root, root.name, "")
    assert ".png" not in project.observe(project.plan("list_files", {}))

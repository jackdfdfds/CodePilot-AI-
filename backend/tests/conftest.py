import time
from uuid import uuid4

import httpx
import pytest
from browser_server import answer
from codepilot.app import create_app
from codepilot.workspaces import LocalProject
from fastapi.testclient import TestClient

URL = "http://127.0.0.1"


FILES = ("range_parser.py", "test_range_parser.py")


def make_project(root):
    if not root.is_dir():
        root.mkdir(parents=True)
        (root / FILES[0]).write_text(
            "def parse_ranges(n):\n    return list(range(1, n + 1))\n", encoding="utf-8"
        )
        (root / FILES[1]).write_text(
            "from range_parser import parse_ranges\n\ndef test_range():\n    assert parse_ranges(2) == [1, 2]\n",
            encoding="utf-8",
        )
    return root


@pytest.fixture
def project(tmp_path):
    return LocalProject(make_project(tmp_path / "source"), "source", "")


def local_client(path, **params) -> TestClient:
    params.setdefault("key", "fixture-credential-only")
    params.setdefault("transport", httpx.MockTransport(answer))
    params.setdefault("source_transport", httpx.MockTransport(lambda _: httpx.Response(404)))
    client = TestClient(create_app(db_path=path, **params), base_url=URL)
    client.test_root = path.parent / "project"
    return client


@pytest.fixture
def db(tmp_path):
    return tmp_path / "测试记录" / "test.sqlite3"


@pytest.fixture
def client(db):
    with local_client(db) as client:
        yield client


def request_data(**options):
    return {
        "goal": "请检查解析器与测试",
        "consent": True,
        "request_id": uuid4().hex,
        "workspace_id": "0" * 32,
        **options,
    }


def register_project(client):
    root = make_project(client.test_root)
    response = client.post("/api/workspaces", json={"path": str(root)})
    response.raise_for_status()
    return response.json()["id"]


def create(client, data=None):
    data = data or request_data()
    if data["workspace_id"] == "0" * 32:
        data["workspace_id"] = register_project(client)
    response = client.post("/api/runs", json=data)
    assert response.status_code == 200, response.text
    return "/api/runs/" + response.json()["id"]


def await_run(client, path, status="waiting", *, revision=0):
    end = time.monotonic() + 4
    while True:
        snapshot = client.get(path).json()
        if snapshot["status"] == status and snapshot["revision"] > revision:
            return snapshot
        if time.monotonic() >= end:
            pytest.fail(f"Expected {status}, got {snapshot['status']} ({snapshot['revision']})")
        time.sleep(0.01)


def pending_endpoint(path, run):
    (op,) = [a for a in run["rounds"][-1]["actions"] if a["status"] == "waiting"]
    return path + "/actions/" + op["id"]


def approve(client, path, run):
    client.post(pending_endpoint(path, run), json={"allow": True}).raise_for_status()

import time
from uuid import uuid4

import pytest
from codepilot.app import create_app
from fastapi.testclient import TestClient

URL = "http://127.0.0.1"


def local_client(path, **params) -> TestClient:
    params.setdefault("key", "")
    return TestClient(create_app(db_path=path, **params), base_url=URL)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "练习目录" / "test.sqlite3"


@pytest.fixture
def client(db):
    with local_client(db) as client:
        yield client


def request_data(mode="demo"):
    return {
        "goal": "请解释这两个练习文件",
        "mode": mode,
        "consent": mode == "deepseek",
        "request_id": uuid4().hex,
    }


def create(client, data=None):
    response = client.post("/api/runs", json=data or request_data())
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

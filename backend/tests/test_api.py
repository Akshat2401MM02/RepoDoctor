import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/api-test.db"

import pytest
from fastapi.testclient import TestClient

from repodoctor.api import app as app_module


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module.worker, "submit", lambda run_id: None)   # don't execute in unit tests
    with TestClient(app_module.app) as c:
        yield c


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] and body["queue"] in ("in-process", "redis")


def test_fixtures_listed(client):
    names = {f["name"] for f in client.get("/api/fixtures").json()}
    assert {"multi_failure_service", "logic_bug", "healthy_control"} <= names


@pytest.mark.parametrize("repo", ["/etc", "../../etc", "nope", "file:///etc/passwd", "https://x; rm -rf /"])
def test_rejects_unsafe_sources(client, repo):
    assert client.post("/api/runs", json={"repo": repo}).status_code == 400


def test_create_and_fetch_run(client):
    rid = client.post("/api/runs", json={"repo": "healthy_control", "use_llm": False}).json()["id"]
    run = client.get(f"/api/runs/{rid}").json()
    assert run["status"] == "queued" and run["repo"] == "healthy_control"
    assert any(r["id"] == rid for r in client.get("/api/runs").json())

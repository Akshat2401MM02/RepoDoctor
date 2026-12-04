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


def test_latest_benchmark_real_repos(client, tmp_path, monkeypatch):
    import json

    from repodoctor.api import app as app_module

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (tmp_path / "results" / "real").mkdir(parents=True)
    (tmp_path / "results" / "latest.json").write_text(json.dumps({"kind": "fixtures"}), encoding="utf-8")
    (tmp_path / "results" / "real" / "latest.json").write_text(json.dumps({"kind": "real"}), encoding="utf-8")
    monkeypatch.setattr(app_module, "BENCHMARK_FIXTURES", fixtures)
    assert client.get("/api/benchmarks/latest").json()["result"]["kind"] == "fixtures"
    assert client.get("/api/benchmarks/latest?kind=real").json()["result"]["kind"] == "real"
    assert client.get("/api/benchmarks/latest?kind=../../etc").status_code == 422

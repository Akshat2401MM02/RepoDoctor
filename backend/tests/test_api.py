import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/api-test.db"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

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


def test_restart_recovers_runs_lost_from_the_in_process_queue(monkeypatch, tmp_path):
    # Without Redis the queue lives in memory: stopping `repodoctor serve` used to leave runs "queued" forever.
    from repodoctor.api import db, worker

    # A private database: recovery rewrites every unfinished run, so never touch a real repodoctor.db.
    engine = create_engine(f"sqlite:///{tmp_path / 'recover.db'}")
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "Session", sessionmaker(engine, expire_on_commit=False))
    submitted = []
    monkeypatch.setattr(worker, "submit", submitted.append)
    monkeypatch.setattr(worker.settings, "redis_url", None)
    db.init_db()
    for rid in ("rq-queued", "rq-running", "rq-done"):
        db.create_run(rid, "healthy_control", False)
    db.update_run("rq-running", status="running")
    db.update_run("rq-done", status="verified")

    recovered = worker.recover_in_process_runs()
    assert "rq-queued" in recovered["requeued"] and "rq-queued" in submitted
    assert recovered["interrupted"] == ["rq-running"] and "rq-done" not in submitted
    row = db.get_run("rq-running")
    assert row.status == "error" and row.error.startswith("interrupted") and row.finished_at

    monkeypatch.setattr(worker.settings, "redis_url", "redis://example:6379/0")   # Redis keeps its own queue
    assert worker.recover_in_process_runs() == {"requeued": [], "interrupted": []}

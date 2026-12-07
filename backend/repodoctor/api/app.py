"""REST + Server-Sent Events API consumed by the React dashboard."""
from __future__ import annotations

import asyncio
import json
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __version__
from ..agent.workspace import new_run_id, resolve_source
from ..analysis.scanner import scan_repository
from ..config import BENCHMARK_FIXTURES, settings
from ..eval.bench import list_fixtures, run_benchmark
from . import db, worker


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    worker.recover_in_process_runs()  # runs queued before the last restart would otherwise stay "queued" forever
    yield


app = FastAPI(title="RepoDoctor API", version=__version__, lifespan=lifespan,
              description="Autonomous repository repair with evidence-based verification.")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
                   allow_methods=["*"], allow_headers=["*"])


class RunRequest(BaseModel):
    repo: str = Field(..., description="Git URL (https://github.com/owner/repo), benchmark fixture name, or server-side path")
    use_llm: bool = True


def _summary(row: db.RunRow) -> dict:
    return {"id": row.id, "repo": row.repo, "status": row.status, "proven_level": row.proven_level,
            "claim": row.claim, "sandbox": row.sandbox, "error": row.error,
            "created_at": row.created_at, "finished_at": row.finished_at}


@app.get("/api/health")
def health() -> dict:
    from ..sandbox import docker_available

    return {"ok": True, "version": __version__, "sandbox": settings.sandbox, "docker": docker_available(),
            "llm": settings.llm_available, "queue": "redis" if settings.redis_url else "in-process"}


@app.post("/api/runs", status_code=202)
def create_run(req: RunRequest) -> dict:
    try:
        kind, _ = resolve_source(req.repo)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if kind == "path" and os.getenv("REPODOCTOR_ALLOW_LOCAL_PATHS") != "1":
        raise HTTPException(400, "server-side paths are disabled; submit a git URL or fixture name")
    run_id = new_run_id()
    db.create_run(run_id, req.repo, req.use_llm)
    worker.submit(run_id)
    return {"id": run_id, "status": "queued"}


@app.get("/api/runs")
def runs() -> list[dict]:
    return [_summary(r) for r in db.list_runs()]


@app.get("/api/runs/{run_id}")
def run(run_id: str) -> dict:
    row = db.get_run(run_id)
    if not row:
        raise HTTPException(404, "run not found")
    return {**_summary(row), "report": row.report}


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str, after: int = 0) -> StreamingResponse:
    if not db.get_run(run_id):
        raise HTTPException(404, "run not found")

    async def stream():
        seq = after
        idle = 0
        while True:
            events = await asyncio.to_thread(db.events_after, run_id, seq)
            for e in events:
                seq = e.seq
                yield f"id: {e.seq}\nevent: {e.type}\ndata: {json.dumps(e.data)}\n\n"
            row = await asyncio.to_thread(db.get_run, run_id)
            if row and row.status in ("verified", "partial", "error") and not events:
                yield f"event: end\ndata: {json.dumps({'status': row.status})}\n\n"
                return
            idle = 0 if events else idle + 1
            if idle and idle % 30 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.4)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}/patch", response_class=PlainTextResponse)
def run_patch(run_id: str) -> str:
    row = db.get_run(run_id)
    if not row or not row.report:
        raise HTTPException(404, "no patch yet")
    return row.report.get("patch", "")


@app.get("/api/runs/{run_id}/report.md", response_class=PlainTextResponse)
def run_report_md(run_id: str) -> str:
    path = settings.runs_dir / run_id / "report.md"
    if not path.exists():
        raise HTTPException(404, "no report yet")
    return path.read_text(encoding="utf-8", errors="replace")


@app.get("/api/fixtures")
def fixtures() -> list[dict]:
    return list_fixtures()


@app.get("/api/scan/{fixture}")
def scan_fixture(fixture: str) -> dict:
    path = BENCHMARK_FIXTURES / fixture
    if not path.is_dir():
        raise HTTPException(404, "unknown fixture")
    return scan_repository(path).model_dump(mode="json")


_bench_lock = threading.Lock()
_bench_state: dict = {"running": False}


@app.post("/api/benchmarks", status_code=202)
def start_benchmark(use_llm: bool = False) -> dict:
    if _bench_state["running"]:
        raise HTTPException(409, "benchmark already running")

    def go():
        with _bench_lock:
            _bench_state.update(running=True, progress=[])
            try:
                run_benchmark(use_llm=use_llm, progress=lambda r: _bench_state["progress"].append(r))
            finally:
                _bench_state["running"] = False

    threading.Thread(target=go, daemon=True).start()
    return {"status": "started"}


@app.get("/api/benchmarks/latest")
def latest_benchmark(kind: Literal["fixtures", "real"] = "fixtures") -> dict:
    """Latest fixture benchmark, or with kind=real the latest `repodoctor bench --repos` results."""
    results = BENCHMARK_FIXTURES.parent / "results"
    path = (results / "real" if kind == "real" else results) / "latest.json"
    data = json.loads(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else None
    return {"running": _bench_state["running"], "progress": _bench_state.get("progress", []), "result": data}


# Serve the built dashboard when present (single-container deployment).
_dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        return FileResponse(_dist / "index.html")

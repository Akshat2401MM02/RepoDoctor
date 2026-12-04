"""Job execution.

With REDIS_URL set, the API enqueues run ids on a Redis list and one or more
`python -m repodoctor.api.worker` processes consume them (horizontal scale,
API stays responsive). Without Redis, runs execute in an in-process thread
pool, which keeps local development to a single command.
"""
from __future__ import annotations

import logging
import traceback
from concurrent.futures import ThreadPoolExecutor

from ..agent.graph import RepoDoctorAgent
from ..config import settings
from ..models import utcnow
from . import db

log = logging.getLogger("repodoctor.worker")
QUEUE = "repodoctor:runs"
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="repodoctor")


def execute(run_id: str) -> None:
    row = db.get_run(run_id)
    if row is None:
        return
    sink = db.EventSink(run_id)
    db.update_run(run_id, status="running")
    try:
        agent = RepoDoctorAgent(row.repo, run_id=run_id, use_llm=bool(row.use_llm), emit=sink)
        report = agent.run()
        db.update_run(
            run_id, status="verified" if report.verified_success else "partial", sandbox=report.sandbox,
            proven_level=report.final_ladder.proven_level if report.final_ladder else 0, claim=report.claim,
            finished_at=utcnow(), report=report.model_dump(mode="json"),
        )
    except Exception as exc:
        log.exception("run %s failed", run_id)
        sink("error", {"message": str(exc), "trace": traceback.format_exc()[-2000:]})
        db.update_run(run_id, status="error", error=str(exc), finished_at=utcnow())


def submit(run_id: str) -> None:
    if settings.redis_url:
        import redis

        redis.Redis.from_url(settings.redis_url).rpush(QUEUE, run_id)
    else:
        _pool.submit(execute, run_id)


def main() -> None:  # pragma: no cover - long-running process
    import redis

    logging.basicConfig(level=logging.INFO)
    db.init_db()
    r = redis.Redis.from_url(settings.redis_url or "redis://localhost:6379/0")
    log.info("worker listening on %s", QUEUE)
    while True:
        item = r.blpop(QUEUE, timeout=5)
        if item:
            execute(item[1].decode())


if __name__ == "__main__":
    main()

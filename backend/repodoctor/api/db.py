"""Persistence: runs and their event streams (PostgreSQL in compose, SQLite by default)."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from ..config import settings
from ..models import utcnow


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    repo: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="queued")   # queued|running|verified|partial|error
    sandbox: Mapped[str | None] = mapped_column(String(100), nullable=True)
    use_llm: Mapped[int] = mapped_column(Integer, default=0)
    proven_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    claim: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class EventRow(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict] = mapped_column(JSON)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


_url = settings.database_url
engine = create_engine(_url, connect_args={"check_same_thread": False} if _url.startswith("sqlite") else {},
                       pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)


def create_run(run_id: str, repo: str, use_llm: bool) -> RunRow:
    with Session.begin() as s:
        row = RunRow(id=run_id, repo=repo, use_llm=int(use_llm))
        s.add(row)
    return row


def update_run(run_id: str, **fields: Any) -> None:
    with Session.begin() as s:
        row = s.get(RunRow, run_id)
        if row:
            for k, v in fields.items():
                setattr(row, k, v)


class EventSink:
    """Callable passed to the agent as `emit`; persists each event in order."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.seq = 0

    def __call__(self, type_: str, data: dict[str, Any]) -> None:
        self.seq += 1
        payload = json.loads(json.dumps(data, default=str))
        with Session.begin() as s:
            s.add(EventRow(run_id=self.run_id, seq=self.seq, type=type_, data=payload))


def events_after(run_id: str, seq: int) -> list[EventRow]:
    with Session() as s:
        return list(s.scalars(select(EventRow).where(EventRow.run_id == run_id, EventRow.seq > seq).order_by(EventRow.seq)))


def list_runs(limit: int = 50) -> list[RunRow]:
    with Session() as s:
        return list(s.scalars(select(RunRow).order_by(RunRow.created_at.desc()).limit(limit)))


def unfinished_runs() -> list[RunRow]:
    """Runs still marked queued or running, oldest first."""
    with Session() as s:
        return list(s.scalars(select(RunRow).where(RunRow.status.in_(("queued", "running")))
                              .order_by(RunRow.created_at)))


def get_run(run_id: str) -> RunRow | None:
    with Session() as s:
        return s.get(RunRow, run_id)

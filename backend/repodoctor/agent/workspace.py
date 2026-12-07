"""Acquire a repository into an isolated run directory."""
from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path

from ..config import BENCHMARK_FIXTURES, settings
from ..fsutil import force_rmtree

IGNORE = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "__pycache__", "*.pyc",
                                ".repodoctor", ".pytest_cache", "repodoctor.expect.json")
GIT_URL = re.compile(r"^(https://|git@)[\w.@:/~-]+$")
FIXTURE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def resolve_source(repo: str) -> tuple[str, str]:
    """Returns (kind, location) where kind is git | fixture | path."""
    if GIT_URL.match(repo):
        return "git", repo
    # Fixture names are bare identifiers: `fixtures / "/etc"` would resolve to /etc.
    if FIXTURE_NAME.match(repo) and (BENCHMARK_FIXTURES / repo).is_dir():
        return "fixture", str(BENCHMARK_FIXTURES / repo)
    path = Path(repo).expanduser()
    if path.is_dir():
        return "path", str(path.resolve())
    raise ValueError(f"'{repo}' is not a git URL, a benchmark fixture name or a directory")


SHIPPED = ".repodoctor/shipped-ignored.txt"


def record_shipped(src: Path, ws: Path) -> None:
    """Remember files the repository commits although an ignore rule matches them (a committed `test.db`).

    The workspace gets a fresh git repository whose excludes (`*.db`, `.env`, ...) would otherwise drop them from
    the baseline, and so from the clean room: tests that rely on them would then fail for RepoDoctor's reasons.
    """
    proc = subprocess.run(["git", "-C", str(src), "ls-files", "-z"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        return
    files = [f for f in proc.stdout.split("\0") if f and (ws / f).is_file()]
    if files:
        (ws / SHIPPED).parent.mkdir(parents=True, exist_ok=True)
        (ws / SHIPPED).write_text("\n".join(files) + "\n", encoding="utf-8")


def acquire(repo: str, run_id: str, runs_dir: Path | None = None) -> Path:
    run_dir = (runs_dir or settings.runs_dir) / run_id
    ws = run_dir / "workspace"
    run_dir.mkdir(parents=True, exist_ok=True)
    kind, loc = resolve_source(repo)
    if kind == "git":
        proc = subprocess.run(["git", "clone", "--depth", "1", loc, str(ws)], capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")
        record_shipped(ws, ws)
        # The clone's history is not needed, and a half-deleted .git (git's pack files are read-only on Windows)
        # stops being a repository: git would then use the enclosing one, e.g. RepoDoctor's own checkout.
        force_rmtree(ws / ".git")
    else:
        shutil.copytree(loc, ws, ignore=IGNORE, symlinks=True)  # never follow links out of the repo
        if (Path(loc) / ".git").exists():
            record_shipped(Path(loc), ws)
    return ws

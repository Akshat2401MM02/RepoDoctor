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


def acquire(repo: str, run_id: str, runs_dir: Path | None = None) -> Path:
    run_dir = (runs_dir or settings.runs_dir) / run_id
    ws = run_dir / "workspace"
    run_dir.mkdir(parents=True, exist_ok=True)
    kind, loc = resolve_source(repo)
    if kind == "git":
        proc = subprocess.run(["git", "clone", "--depth", "1", loc, str(ws)], capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")
        # The clone's history is not needed, and a half-deleted .git (git's pack files are read-only on Windows)
        # stops being a repository: git would then use the enclosing one, e.g. RepoDoctor's own checkout.
        force_rmtree(ws / ".git")
    else:
        shutil.copytree(loc, ws, ignore=IGNORE, symlinks=True)  # never follow links out of the repo
    return ws

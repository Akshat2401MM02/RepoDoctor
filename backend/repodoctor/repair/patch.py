"""Git-backed change tracking: the workspace is committed before any repair so
the final result is a real `git apply`-able patch."""
from __future__ import annotations

import subprocess
from pathlib import Path

EXCLUDES = ["/.repodoctor/", "/.env", "node_modules/", "__pycache__/", "*.pyc", "*.db", "*.sqlite3",
            ".pytest_cache/", "*.egg-info/", "package-lock.json"]


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "user.name=RepoDoctor", "-c", "user.email=bot@repodoctor.dev",
                           "-c", "commit.gpgsign=false", *args], cwd=ws, capture_output=True, text=True)


def snapshot(ws: Path) -> str:
    """Record the pristine state. Works whether or not the repo already has git history."""
    if not (ws / ".git").exists():
        _git(ws, "init", "-q")
    info = ws / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    with open(info / "exclude", "a", encoding="utf-8") as fh:
        fh.write("\n# repodoctor\n" + "\n".join(EXCLUDES) + "\n")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-q", "--allow-empty", "-m", "repodoctor: baseline")
    return _git(ws, "rev-parse", "HEAD").stdout.strip()


def diff(ws: Path, base: str) -> tuple[str, list[str]]:
    _git(ws, "add", "-A", "-N")
    patch = _git(ws, "diff", base, "--", ".").stdout
    files = [f for f in _git(ws, "diff", "--name-only", base, "--", ".").stdout.splitlines() if f]
    return patch, files

"""Git-backed change tracking: the workspace is committed before any repair so
the final result is a real `git apply`-able patch."""
from __future__ import annotations

import subprocess
from pathlib import Path

from ..fsutil import force_rmtree

EXCLUDES = ["/.repodoctor/", "/.env", "node_modules/", "__pycache__/", "*.pyc", "*.db", "*.sqlite3",
            ".pytest_cache/", "*.egg-info/", "package-lock.json"]
# Lockfile churn from `npm install` stays out of the patch, but a lockfile the repository ships is part of it:
# Dockerfiles copy it, so the clean room must have it too.
LOCKFILE = "package-lock.json"
NO_LOCKFILE_CHURN = f":(exclude,glob)**/{LOCKFILE}"
# A database file the repository commits (kept for the clean room) is rewritten by running the app or its tests:
# that is runtime state, never a repair.
NO_DB_CHURN = [":(exclude,glob)**/*.db", ":(exclude,glob)**/*.sqlite3"]


# The workspace repository is RepoDoctor's own, made in its runs directory. On Windows git can refuse it as
# "dubious ownership" (owner differs from the current user), and every later git call then fails silently.
GIT_CONFIG = ["-c", "user.name=RepoDoctor", "-c", "user.email=bot@repodoctor.dev", "-c", "commit.gpgsign=false",
              "-c", "core.autocrlf=false", "-c", "core.longpaths=true", "-c", "core.quotepath=false"]


def git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git on the workspace's own repository, and only that one.

    --git-dir/--work-tree pin it: without them git searches parent folders, and a workspace lacking a valid .git
    (runs/ lives inside the RepoDoctor checkout) would commit to, and `reset --hard`, the enclosing repository.
    """
    root = ws.resolve()
    return subprocess.run(["git", f"--git-dir={(root / '.git').as_posix()}", f"--work-tree={root.as_posix()}",
                           "-c", f"safe.directory={root.as_posix()}", *GIT_CONFIG, *args], cwd=root,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def snapshot(ws: Path) -> str:
    """Record the pristine state. Works whether or not the repo already has git history."""
    if (ws / ".git").exists() and git(ws, "rev-parse", "--git-dir").returncode != 0:
        force_rmtree(ws / ".git")  # leftovers of a .git that is no longer a repository
    if not (ws / ".git").exists():
        init = git(ws, "init", "-q")
        if init.returncode != 0:
            raise RuntimeError(f"git init failed in the workspace: {init.stderr.strip()[-500:]}")
    info = ws / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    with open(info / "exclude", "a", encoding="utf-8") as fh:
        fh.write("\n# repodoctor\n" + "\n".join(EXCLUDES) + "\n")
    added = git(ws, "add", "-A")
    shipped = [p.relative_to(ws).as_posix() for p in ws.rglob(LOCKFILE)
               if "node_modules" not in p.parts and ".git" not in p.parts]
    listed = ws / ".repodoctor" / "shipped-ignored.txt"  # written by agent.workspace.record_shipped
    if listed.is_file():
        shipped += [f for f in listed.read_text(encoding="utf-8").splitlines()
                    if f and not f.startswith(".repodoctor/") and (ws / f).is_file()]
    for i in range(0, len(shipped), 200):
        git(ws, "add", "-f", "--", *shipped[i:i + 200])  # tracked files are listed by `git ls-files` despite the exclude
    git(ws, "commit", "-q", "--allow-empty", "-m", "repodoctor: baseline")
    head = git(ws, "rev-parse", "HEAD")
    if head.returncode != 0 or added.returncode != 0:
        # Without a baseline there is no patch, no rollback and no clean room: stop rather than guess.
        raise RuntimeError(f"git could not snapshot the workspace: {(added.stderr or head.stderr).strip()[-500:]}")
    return head.stdout.strip()


def diff(ws: Path, base: str) -> tuple[str, list[str]]:
    git(ws, "add", "-A", "-N")
    patch = git(ws, "diff", base, "--", ".", NO_LOCKFILE_CHURN, *NO_DB_CHURN).stdout
    files = [f for f in git(ws, "diff", "--name-only", base, "--", ".", NO_LOCKFILE_CHURN, *NO_DB_CHURN).stdout.splitlines() if f]
    return patch, files


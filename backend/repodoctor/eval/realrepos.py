"""Real-repository benchmark targets.

A repos file lists one repository per line::

    # comments and blank lines are ignored
    https://github.com/owner/repo                 # default branch HEAD
    https://github.com/owner/repo  v1.2.0         # a tag or branch
    https://github.com/owner/repo  3f2c1a9...     # a full commit SHA (most reproducible)
    https://github.com/owner/repo/tree/develop    # ref taken from a GitHub tree URL
    owner/repo                                    # shorthand for https://github.com/owner/repo

Each repository is fetched once and pinned to the resolved commit. Both agents then start
from that same local snapshot, so they are compared on identical input, and the commit is
recorded in the results so the run can be reproduced.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..agent.workspace import GIT_URL

SHORTHAND = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TREE_URL = re.compile(r"^(https://github\.com/[^/]+/[^/]+)/tree/(.+)$")
REF = re.compile(r"^[\w./-]+$")


@dataclass(frozen=True)
class RepoSpec:
    url: str
    ref: str | None = None

    @property
    def slug(self) -> str:
        """owner/repo, used as the row label in results."""
        path = re.sub(r"^(https://[^/]+/|git@[^:]+:)", "", self.url).removesuffix("/").removesuffix(".git")
        return path + (f"@{self.ref}" if self.ref else "")


def parse_repo_line(line: str) -> RepoSpec | None:
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    parts = line.split()
    if len(parts) > 2:
        raise ValueError(f"expected '<url> [ref]', got {line!r}")
    url, ref = parts[0], (parts[1] if len(parts) == 2 else None)
    if SHORTHAND.match(url) and not url.startswith("."):
        url = f"https://github.com/{url}"
    url = url.removesuffix("/")
    if m := TREE_URL.match(url):
        if ref:
            raise ValueError(f"ref given twice in {line!r}")
        url, ref = m.group(1), m.group(2)
    if not GIT_URL.match(url):
        raise ValueError(f"not a git URL: {url!r}")
    if ref is not None and (not REF.match(ref) or ref.startswith("-")):
        raise ValueError(f"invalid ref: {ref!r}")
    return RepoSpec(url=url, ref=ref)


def load_repos_file(path: Path) -> list[RepoSpec]:
    specs: list[RepoSpec] = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            spec = parse_repo_line(raw)
        except ValueError as exc:
            raise ValueError(f"{path}:{n}: {exc}") from None
        if spec and spec not in specs:
            specs.append(spec)
    if not specs:
        raise ValueError(f"{path}: no repositories listed")
    return specs


def _git(args: list[str], cwd: Path, timeout: int = 600) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout.strip()


def _force_remove(func, path, _exc) -> None:
    """Windows: git marks pack files read-only, which makes rmtree fail; clear the bit and retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def checkout(url: str, ref: str | None, dest: Path) -> str:
    """Shallow-fetch `ref` (default: remote HEAD) of `url` into `dest`. Returns the commit SHA."""
    if dest.exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(dest, onexc=_force_remove)
        else:  # onerror is deprecated from 3.12 but is the only option on 3.11
            shutil.rmtree(dest, onerror=_force_remove)
    dest.mkdir(parents=True)
    _git(["init", "-q"], dest)
    _git(["fetch", "-q", "--depth", "1", "--", url, ref or "HEAD"], dest)
    _git(["-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], dest)
    return _git(["rev-parse", "HEAD"], dest)

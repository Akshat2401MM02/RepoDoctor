"""Clean-room re-verification.

Passing the ladder inside the sandbox the agent has been mutating is not proof:
a `pip install foo` typed during debugging makes imports pass without fixing
the repository. The clean room rebuilds the repo from *only* the files that
would ship (tracked + new, minus ignored artefacts), replays the documented
setup steps in a brand-new sandbox, and climbs the ladder again.
"""
from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from ..analysis.scanner import scan_repository
from ..fsutil import force_rmtree
from ..models import CheckResult, LadderResult
from ..repair.patch import git
from ..sandbox import make_sandbox
from .ladder import VerificationLadder


def export_tree(ws: Path, dest: Path) -> list[str]:
    proc = git(ws, "ls-files", "-co", "--exclude-standard", "-z")
    if proc.returncode != 0:
        # An empty clean room would "pass" every rung vacuously: never verify nothing.
        raise RuntimeError(f"clean room: git could not list the workspace files: {proc.stderr.strip()[-500:]}")
    files = [f for f in proc.stdout.split("\0") if f]
    if not files and any(p.name != ".git" for p in ws.iterdir()):
        raise RuntimeError("clean room: git listed no files in a non-empty workspace")
    force_rmtree(dest)
    dest.mkdir(parents=True)
    for f in files:
        src = ws / f
        if src.is_file():
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / f)
    return files


def cleanroom_verify(ws: Path, sandbox_mode: str | None, replay: list[str], python_version: str | None = None,
                     tooling: list[str] | None = None, start_wait: float = 4.0, command_timeout: int = 600,
                     on_check: Callable[[CheckResult], None] | None = None) -> tuple[LadderResult, list[dict]]:
    room = ws.parent / "cleanroom"
    export_tree(ws, room)
    for t in tooling or []:  # RepoDoctor's own helper scripts referenced by replayed steps
        if (ws / t).exists():
            (room / t).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws / t, room / t)
    profile = scan_repository(room)
    sb = make_sandbox(room, python_version or profile.python_requires, sandbox_mode,
                      needs_node="node" in profile.ecosystems, project_dir=profile.python_root)
    logs: list[dict] = []
    try:
        setup = sb.setup()
        if not setup.ok:
            raise RuntimeError(f"clean-room sandbox setup failed: {setup.tail(10)}")
        project = room / profile.python_root
        if (project / ".env.example").exists() and not (project / ".env").exists():
            shutil.copy2(project / ".env.example", project / ".env")
            logs.append({"command": sb.in_project("cp .env.example .env"), "exit_code": 0})
        ladder = VerificationLadder(sb, profile, start_wait=start_wait, command_timeout=command_timeout, on_check=on_check)
        if replay:
            install = ladder.install_command()
            if install:
                logs.append(sb.run(install, timeout=command_timeout).as_log())
            for cmd in replay:
                logs.append(sb.run(cmd, timeout=command_timeout).as_log())
        result = ladder.run()
    finally:
        sb.teardown()
    return result, logs

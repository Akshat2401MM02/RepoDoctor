"""Clean-room re-verification.

Passing the ladder inside the sandbox the agent has been mutating is not proof:
a `pip install foo` typed during debugging makes imports pass without fixing
the repository. The clean room rebuilds the repo from *only* the files that
would ship (tracked + new, minus ignored artefacts), replays the documented
setup steps in a brand-new sandbox, and climbs the ladder again.
"""
from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from ..analysis.scanner import scan_repository
from ..models import CheckResult, LadderResult
from ..sandbox import make_sandbox
from .ladder import VerificationLadder


def export_tree(ws: Path, dest: Path) -> list[str]:
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ws,
                           capture_output=True, text=True).stdout.splitlines()
    if dest.exists():
        shutil.rmtree(dest)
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
                      needs_node="node" in profile.ecosystems)
    logs: list[dict] = []
    try:
        setup = sb.setup()
        if not setup.ok:
            raise RuntimeError(f"clean-room sandbox setup failed: {setup.tail(10)}")
        if (room / ".env.example").exists() and not (room / ".env").exists():
            shutil.copy2(room / ".env.example", room / ".env")
            logs.append({"command": "cp .env.example .env", "exit_code": 0})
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

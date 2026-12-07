"""A deliberately typical "basic LLM agent" baseline.

It does what most coding agents do when asked to "make this repo run":
install the requirements; if that fails, strip version pins and retry; if a
ModuleNotFoundError shows up when running the tests, pip-install the module
name verbatim; then declare success as soon as installation exits 0.

The baseline's *claim* is recorded, then RepoDoctor's ladder is run against
the baseline's final workspace to measure what was actually proven. The gap
between the two is the core metric of the evaluation.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..agent.workspace import acquire, new_run_id
from ..analysis.scanner import scan_repository
from ..models import Report, utcnow
from ..repair.patch import diff, snapshot
from ..sandbox import make_sandbox
from ..verify.cleanroom import cleanroom_verify
from ..verify.ladder import VerificationLadder


def run_baseline(repo: str, sandbox_mode: str | None = None, runs_dir: Path | None = None,
                 label: str | None = None) -> Report:
    run_id = "baseline-" + new_run_id()
    ws = acquire(repo, run_id, runs_dir)
    base = snapshot(ws)
    profile = scan_repository(ws)
    sb = make_sandbox(ws, profile.python_requires, sandbox_mode, needs_node="node" in profile.ecosystems,
                      project_dir=profile.python_root)
    sb.setup()
    report = Report(run_id=run_id, repo=label or repo, agent="baseline", sandbox=sb.describe(), profile=profile)
    try:
        ladder = VerificationLadder(sb, profile)
        cmd = ladder.install_command()
        claimed = True
        if cmd:
            res = sb.run(cmd)
            if not res.ok:
                # Naive fix: drop every version pin and try again.
                for req in (ws / profile.python_root).glob("requirements*.txt"):
                    req.write_text(re.sub(r"^([A-Za-z0-9._-]+)\s*[=<>!~].*$", r"\1", req.read_text(encoding="utf-8", errors="replace"), flags=re.M))
                res = sb.run(cmd)
            claimed = res.ok
            if claimed and profile.test_framework == "pytest":
                # Naive fix: pip install whatever module name the traceback mentions, once.
                t = sb.run(sb.in_project("python -m pytest -q -x --tb=line -p no:cacheprovider"), timeout=300)
                for mod in dict.fromkeys(re.findall(r"No module named '([\w]+)", t.output)):
                    sb.run(f"python -m pip install -q {mod}")
        report.claimed_success = claimed
        report.claim = ("Dependencies installed successfully - the project should now work."
                        if claimed else "Could not install dependencies.")
        # What the baseline's own sandbox shows (polluted by ad-hoc pip installs)...
        report.loop_ladder = VerificationLadder(sb, profile).run()
    finally:
        sb.teardown()
    # ...versus independent clean-room verification of what it actually changed.
    final, logs = cleanroom_verify(ws, sandbox_mode, replay=[])
    report.initial_ladder = report.final_ladder = final
    report.cleanroom_log = logs
    report.verified_success = final.verified
    report.patch, report.changed_files = diff(ws, base)
    report.stop_reason = "baseline finished"
    report.finished_at = utcnow()
    return report

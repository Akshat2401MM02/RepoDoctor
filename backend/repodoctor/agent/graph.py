"""The RepoDoctor agent, expressed as a LangGraph state machine.

    analyze ─► provision ─► verify ──(all green / budget)──► finalize
                              ▲   │
                              │   ▼
                            apply ◄─ plan ◄─ diagnose
                                      │
                                      └─(nothing left to try)──► finalize

Design points:
* The ladder is the only source of truth: the agent never "decides" it is done.
* Rules first, LLM only for what rules cannot explain.
* Every iteration is checkpointed in git; a repair that lowers the proven
  level or the number of passing rungs is rolled back automatically.
* Actions are fingerprinted so the agent never retries an identical fix.
"""
from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from ..analysis.scanner import scan_repository
from ..config import settings
from ..diagnosis.classifier import diagnose_check, static_diagnoses
from ..models import (
    LADDER_ORDER,
    LEVEL_LABELS,
    ActionOutcome,
    Diagnosis,
    FailureKind,
    Iteration,
    LadderResult,
    Level,
    RepairAction,
    Report,
    Status,
    utcnow,
)
from ..repair.actions import Executor
from ..repair.llm import LLMPlanner
from ..repair.patch import diff, git, snapshot
from ..repair.rules import RuleEngine
from ..sandbox import make_sandbox
from ..verify.cleanroom import cleanroom_verify
from ..verify.ladder import VerificationLadder
from .workspace import acquire, new_run_id

Emit = Callable[[str, dict[str, Any]], None]


class AgentState(TypedDict, total=False):
    iteration: int
    ladder: LadderResult
    diagnoses: list[Diagnosis]
    actions: list[RepairAction]
    stop_reason: str


def _noop(event: str, data: dict[str, Any]) -> None:
    pass


def describe_outcome(ladder: LadderResult, unresolved: list[Diagnosis]) -> str:
    """The verdict in words: what was proven, what failed and why, what was not checked. Never more than the ladder showed.

    Rungs that do not apply are named as such ("no tests") rather than counted as proven, and failures caused by the
    machine (no database server running) are separated from failures of the code.
    """
    label = {lvl: LEVEL_LABELS[lvl].lower() for lvl in LADDER_ORDER}
    passed = [label[c.level] for c in ladder.checks if c.status == Status.PASS]
    not_applicable = [c for c in ladder.checks if c.status == Status.NA]
    failed = [c for c in ladder.checks if c.status == Status.FAIL]
    skipped = [label[c.level] for c in ladder.checks if c.status == Status.SKIP]
    env = [d for d in unresolved if d.data.get("environment")]
    na = "; ".join(f"{label[c.level]}: {c.summary}" for c in not_applicable)
    if ladder.verified:
        ran = {c.level for c in ladder.checks if c.status == Status.PASS} & {Level.START, Level.TESTS}
        if not ran:
            return (f"Verified importable, not run. Proven: {', '.join(passed)}; but nothing could be executed "
                    f"({na}). Runtime behaviour is unproven.")
        return (f"Verified runnable. Proven: {', '.join(passed)} ({ladder.scoreline()})."
                + (f" Not applicable: {na}." if na else ""))
    if ladder.all_green:
        return ("Not proven: nothing could be run. No rung beyond installation applied "
                f"({ladder.scoreline()}), so there is no evidence the project works.")
    parts = [f"Not fully runnable. Proven: {', '.join(passed) or 'nothing'}."]
    env_levels = {d.level for d in env}
    code_failures = [c for c in failed if c.level not in env_levels]
    if code_failures:
        parts.append("Failing: " + "; ".join(f"{label[c.level]} ({c.summary})" for c in code_failures) + ".")
    if env:
        # "a running database server" (from a crash log) and "a running PostgreSQL server at localhost:5432"
        # (from the database probe) are one missing server: keep the specific description.
        specific = [d for d in env if d.kind != FailureKind.DB_UNREACHABLE or d.data.get("host")]
        if any(d.kind == FailureKind.DB_UNREACHABLE for d in specific):
            env = specific
        reasons = list(dict.fromkeys(d.message for d in env))
        blocked = [label[c.level] for c in failed if c.level in env_levels]
        parts.append("Needs something this machine does not provide: " + "; ".join(reasons)
                     + (f" (this blocks: {', '.join(blocked)})" if blocked else "") + ".")
    if skipped:
        parts.append(f"Not run, blocked by an earlier failure: {', '.join(skipped)}.")
    if na:
        parts.append(f"Not applicable: {na}.")
    return " ".join(parts)


class RepoDoctorAgent:
    def __init__(self, repo: str, run_id: str | None = None, sandbox_mode: str | None = None,
                 max_iterations: int | None = None, use_llm: bool = True, emit: Emit | None = None,
                 llm_planner: LLMPlanner | None = None, runs_dir: Path | None = None, label: str | None = None):
        self.repo = repo
        self.label = label or repo  # what reports show: e.g. the GitHub URL when `repo` is a local checkout
        self.run_id = run_id or new_run_id()
        self.sandbox_mode = sandbox_mode
        self.max_iterations = max_iterations or settings.max_iterations
        self.emit = emit or _noop
        self.llm = llm_planner if llm_planner is not None else (LLMPlanner() if use_llm else LLMPlanner(client=None))
        self.runs_dir = runs_dir or settings.runs_dir
        self.attempted: set[str] = set()
        self.attempted_titles: list[str] = []
        self.report: Report | None = None
        self._pending: Iteration | None = None
        self._unresolved: list[Diagnosis] = []

    # ================================================================ nodes
    def analyze(self, state: AgentState) -> AgentState:
        self.emit("phase", {"phase": "analyze", "message": f"Acquiring {self.label}"})
        self.ws = acquire(self.repo, self.run_id, self.runs_dir)
        self.base_commit = snapshot(self.ws)
        self.profile = scan_repository(self.ws)
        p = self.profile
        self.emit("analysis", {
            "ecosystems": p.ecosystems, "files": p.file_count, "loc": p.loc, "manifests": p.manifests,
            "declared": len(p.declared_deps), "imports": len(p.used_imports),
            "undeclared": p.undeclared_imports, "env_required": [e.name for e in p.env_vars if e.required],
            "entrypoints": p.entrypoints, "database": p.database.model_dump(), "tests": p.static_test_count,
            "deploy_files": p.deploy_files, "python_requires": p.python_requires,
            "graph": {"nodes": len(p.graph_nodes), "edges": len(p.graph_edges)},
        })
        return {"iteration": 0}

    def provision(self, state: AgentState) -> AgentState:
        self.sandbox = make_sandbox(self.ws, self.profile.python_requires, self.sandbox_mode,
                                    needs_node="node" in self.profile.ecosystems, project_dir=self.profile.python_root)
        self.emit("phase", {"phase": "provision", "message": f"Provisioning sandbox: {self.sandbox.describe()}"})
        res = self.sandbox.setup()
        if not res.ok:
            raise RuntimeError(f"sandbox setup failed: {res.tail(20)}")
        # The documented first step (`cp .env.example .env`), done here exactly as the clean room and the runbook
        # do it: otherwise the loop fails on settings the clean room then finds, and the two verdicts disagree.
        project = self.ws / self.profile.python_root
        if (project / ".env.example").is_file() and not (project / ".env").exists():
            shutil.copy2(project / ".env.example", project / ".env")
            if self.profile.python_root:  # a local .env is never part of the patch (the root one is excluded already)
                with open(self.ws / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
                    fh.write(f"/{self.profile.python_root}/.env\n")
        self.report = Report(run_id=self.run_id, repo=self.label, sandbox=self.sandbox.describe(),
                             profile=self.profile.model_copy(deep=True))  # snapshot before repairs mutate it
        self.executor = Executor(self.sandbox)
        self.rules = RuleEngine(self.sandbox, self.profile)
        self.ladder = VerificationLadder(
            self.sandbox, self.profile, start_wait=settings.start_probe_seconds,
            command_timeout=settings.command_timeout,
            on_check=lambda c: self.emit("check", c.model_dump(mode="json", exclude={"details"}) | {
                "label": LEVEL_LABELS[c.level]}))
        return {}

    def verify(self, state: AgentState) -> AgentState:
        it = state.get("iteration", 0)
        self.emit("phase", {"phase": "verify", "iteration": it, "message": "Climbing the verification ladder"})
        ladder = self.ladder.run()
        assert self.report is not None
        if self.report.initial_ladder is None:
            self.report.initial_ladder = ladder
        if self._pending is not None:
            pend = self._pending
            pend.proven_after = ladder.proven_level
            prev_ladder = state["ladder"]
            regressed = (ladder.proven_level < pend.proven_before) or (ladder.passed < prev_ladder.passed)
            if regressed and any(o.applied for o in pend.outcomes):
                self._rollback(pend.index)
                for o in pend.outcomes:
                    if o.applied:
                        o.applied, o.error = False, "rolled back: verification regressed after this change"
                self.emit("rollback", {"iteration": pend.index, "from": pend.proven_before, "to": ladder.proven_level})
                ladder = prev_ladder
                pend.proven_after = ladder.proven_level
            pend.ladder_after = ladder
            self.report.iterations.append(pend)
            self._pending = None
        self.emit("ladder", {"iteration": it, "proven_level": ladder.proven_level, "passed": ladder.passed,
                             "applicable": ladder.applicable, "scoreline": ladder.scoreline()})
        return {"ladder": ladder}

    def diagnose(self, state: AgentState) -> AgentState:
        ladder = state["ladder"]
        first = ladder.first_failure
        failing = [c for c in ladder.checks if c.status == Status.FAIL and (c is first or c.level == Level.DEPLOY)]
        diags: list[Diagnosis] = []
        for check in failing:
            diags.extend(diagnose_check(check, self.profile))
        # A database URL nobody set breaks the start and the tests before the database rung is ever "first"
        # (fastapi-tdd-docker: the app's startup hook fails on DATABASE_URL=None). Provide it with the rest.
        db = ladder.get(Level.DATABASE)
        if first and first.level != Level.DATABASE and db and db.status == Status.FAIL:
            diags.extend(d for d in diagnose_check(db, self.profile) if d.kind == FailureKind.MISSING_ENV_VAR)
        # Static findings (an import no manifest declares) only become repairs once something fails because of them:
        # the module then fails to import and the runtime diagnosis names it. On real repositories, editing manifests
        # on static evidence alone added packages the project already had (starlette via fastapi, faiss via faiss-cpu)
        # or the wrong project altogether. Node imports have no runtime probe, so they stay.
        if first and first.level in (Level.INSTALL, Level.IMPORT, Level.START, Level.TESTS):
            known = {d.subject for d in diags}
            diags.extend(d for d in static_diagnoses(self.profile)
                         if d.subject not in known and d.kind != FailureKind.UNDECLARED_IMPORT)
        for d in diags:
            self.emit("diagnosis", d.model_dump(mode="json"))
        return {"diagnoses": diags}

    def plan(self, state: AgentState) -> AgentState:
        diags = state.get("diagnoses", [])
        actions, unhandled = self.rules.plan(diags)
        fresh = [a for a in actions if a.fingerprint not in self.attempted]
        stale = {a.diagnosis for a in actions if a.fingerprint in self.attempted}
        # Diagnoses whose rule already ran without effect escalate to the LLM.
        unhandled += [d for d in diags if d.key in stale]
        if unhandled and self.llm.available and not fresh:
            ladder = state["ladder"]
            log = "\n".join(c.log_tail for c in ladder.checks if c.status == Status.FAIL)
            self.emit("phase", {"phase": "plan", "message": f"Consulting LLM planner for {len(unhandled)} unresolved diagnosis(es)"})
            for _ in range(2):  # one retry, feeding the policy rejection back to the model
                llm_actions, note = self.llm.plan(self.ws, self.profile, unhandled, log, self.attempted_titles)
                self.emit("llm", {"note": note, "actions": [a.title for a in llm_actions]})
                llm_actions = [a for a in llm_actions if a.fingerprint not in self.attempted]
                if llm_actions:
                    fresh += llm_actions
                    break
                if "rejected by policy" not in note:
                    break
                self.attempted_titles.append(f"REJECTED - {note}")
        self._unresolved = [d for d in unhandled if not any(a.diagnosis == d.key for a in fresh)]
        for a in fresh:
            self.emit("plan", a.model_dump(mode="json"))
        return {"actions": fresh}

    def apply(self, state: AgentState) -> AgentState:
        it = state.get("iteration", 0) + 1
        ladder = state["ladder"]
        self._checkpoint(it)
        outcomes: list[ActionOutcome] = []
        for action in state.get("actions", []):
            self.attempted.add(action.fingerprint)
            self.attempted_titles.append(action.title)
            self.emit("phase", {"phase": "apply", "iteration": it, "message": action.title})
            outcome = self.executor.apply(action)
            outcomes.append(outcome)
            self.emit("action", {"title": action.title, "kind": action.kind, "source": action.source,
                                 "applied": outcome.applied, "error": outcome.error})
        first = ladder.first_failure
        self._pending = Iteration(index=it, failing_level=first.level if first else None,
                                  diagnoses=state.get("diagnoses", []), outcomes=outcomes,
                                  proven_before=ladder.proven_level)
        return {"iteration": it}

    def cleanroom(self, state: AgentState) -> AgentState:
        assert self.report is not None
        r = self.report
        r.loop_ladder = state["ladder"]
        self._pin_added_dependencies()
        self.sandbox.teardown()
        self.emit("phase", {"phase": "cleanroom",
                            "message": "Rebuilding from the patch alone in a fresh sandbox and re-verifying"})
        replay, tooling = [], []
        for it in r.iterations:
            for o in it.outcomes:
                if o.applied and o.action.kind == "run_migrations":
                    replay.extend(o.action.commands)
                    tooling.extend(c.split()[1] for c in o.action.commands if ".repodoctor/" in c)
        final, logs = cleanroom_verify(
            self.ws, self.sandbox_mode, replay, python_version=getattr(self.sandbox, "python_version", None),
            tooling=tooling, start_wait=settings.start_probe_seconds, command_timeout=settings.command_timeout,
            on_check=lambda c: self.emit("check", c.model_dump(mode="json", exclude={"details"}) | {
                "label": LEVEL_LABELS[c.level], "cleanroom": True}))
        r.cleanroom_log = logs
        if r.loop_ladder.passed > final.passed:
            self.emit("reproducibility_gap", {"loop": r.loop_ladder.scoreline(), "cleanroom": final.scoreline()})
        return {"ladder": final}

    def finalize(self, state: AgentState) -> AgentState:
        assert self.report is not None
        ladder = state["ladder"]
        r = self.report
        r.final_ladder = ladder
        r.stop_reason = getattr(self, "_stop_reason", None) or ("all applicable rungs proven" if ladder.verified else "stopped")
        if r.reproducibility_gap:
            r.stop_reason += "; clean-room rebuild did not reproduce the working-sandbox result"
        r.patch, r.changed_files = diff(self.ws, self.base_commit)
        r.setup_commands = self._runbook()
        r.sandbox = self.sandbox.describe()  # after any interpreter switch, so the header matches the runbook
        if not ladder.verified:
            final_diags: list[Diagnosis] = []
            for c in ladder.checks:
                if c.status == Status.FAIL:
                    final_diags.extend(diagnose_check(c, self.profile))
            r.unresolved = final_diags or self._unresolved
        r.verified_success = ladder.verified
        r.claimed_success = ladder.verified  # RepoDoctor only claims what the ladder proved
        top = ladder.proven_level
        r.claim = describe_outcome(ladder, r.unresolved)
        r.llm_calls = self.llm.calls
        r.finished_at = utcnow()
        self._write_outputs()
        self.emit("done", {"verified": r.verified_success, "claim": r.claim, "proven_level": top,
                           "changed_files": r.changed_files, "duration_s": round(r.duration_s, 1)})
        return {}

    # ================================================================ routing
    def route_after_verify(self, state: AgentState) -> str:
        if state["ladder"].verified:
            self._stop_reason = "all applicable rungs proven"
            return "cleanroom"
        if state.get("iteration", 0) >= self.max_iterations:
            self._stop_reason = f"iteration budget ({self.max_iterations}) exhausted"
            return "cleanroom"
        return "diagnose"

    def route_after_plan(self, state: AgentState) -> str:
        if state.get("actions"):
            return "apply"
        self._stop_reason = "no further safe repair available"
        return "cleanroom"

    # ================================================================ helpers
    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return git(self.ws, *args)

    def _checkpoint(self, it: int) -> None:
        self._git("add", "-A")
        self._git("commit", "-q", "--allow-empty", "-m", f"repodoctor: checkpoint before iteration {it}")
        self._checkpoints = getattr(self, "_checkpoints", {})
        self._checkpoints[it] = self._git("rev-parse", "HEAD").stdout.strip()

    def _rollback(self, it: int) -> None:
        commit = self._checkpoints.get(it)
        if commit:
            self._git("reset", "-q", "--hard", commit)

    def _pin_added_dependencies(self) -> None:
        """Pin dependencies the agent added to the exact versions that passed verification."""
        if "python" not in self.profile.ecosystems or not self.report:
            return
        from ..repair.actions import _set_requirement

        for it in self.report.iterations:
            for o in it.outcomes:
                if not o.applied:
                    continue
                for e in o.action.file_edits:
                    if e.get("op") == "add_requirement" and not e.get("spec"):
                        res = self.sandbox.run(f"python -m pip show {e['package']}", timeout=60)
                        ver = next((l.split(":", 1)[1].strip() for l in res.stdout.splitlines() if l.startswith("Version:")), None)
                        if ver:
                            try:
                                _set_requirement(self.ws / e["path"], e["package"], f"=={ver}")
                            except Exception:
                                pass

    def _runbook(self) -> list[str]:
        cmds = [f"# sandbox: {self.sandbox.describe()}"]
        if self.profile.python_requires:
            cmds.append(f"# python: {self.profile.python_requires}")
        install = self.ladder.install_command()
        sb, project = self.sandbox, self.profile.python_root
        if (self.ws / project / ".env.example").exists():
            cmds.append(sb.in_project("cp .env.example .env") + "  # review values, replace placeholders")
        from ..analysis.manifests import vcs_version_env

        for key, value in vcs_version_env(self.ws / project).items():
            cmds.append(f"export {key}={value}  # version comes from git tags, which a copy without history lacks")
        if install:
            cmds.append(install.replace(".repodoctor/pyproject-deps.txt", "<pyproject dependencies>"))
        assert self.report
        for it in self.report.iterations:
            for o in it.outcomes:
                if o.applied:
                    cmds.extend(c for c in o.action.setup_commands if "cp .env.example" not in c)
        if self.profile.entrypoints:
            entry = self.profile.entrypoints[0]
            cmds.append(entry["command"] if entry["kind"] == "node" else sb.in_project(entry["command"]))
        if self.profile.test_framework == "pytest":
            cmds.append(sb.in_project("python -m pytest -q"))
        return cmds

    def _write_outputs(self) -> None:
        from ..report.render import render_markdown

        assert self.report
        out = self.ws.parent
        (out / "report.json").write_text(self.report.model_dump_json(indent=2), encoding="utf-8")
        (out / "report.md").write_text(render_markdown(self.report), encoding="utf-8")
        (out / "repodoctor.patch").write_text(self.report.patch, encoding="utf-8")
        (out / "setup.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + "\n".join(self.report.setup_commands) + "\n", encoding="utf-8")

    # ================================================================ graph
    def build_graph(self):
        try:
            from langgraph.graph import END, StateGraph
        except ImportError:  # pragma: no cover - minimal fallback runner
            return _FallbackGraph(self)
        g = StateGraph(AgentState)
        for name in ("analyze", "provision", "verify", "diagnose", "plan", "apply", "cleanroom", "finalize"):
            g.add_node(name, getattr(self, name))
        g.set_entry_point("analyze")
        g.add_edge("analyze", "provision")
        g.add_edge("provision", "verify")
        g.add_conditional_edges("verify", self.route_after_verify, {"cleanroom": "cleanroom", "diagnose": "diagnose"})
        g.add_edge("diagnose", "plan")
        g.add_conditional_edges("plan", self.route_after_plan, {"apply": "apply", "cleanroom": "cleanroom"})
        g.add_edge("apply", "verify")
        g.add_edge("cleanroom", "finalize")
        g.add_edge("finalize", END)
        return g.compile()

    def run(self) -> Report:
        graph = self.build_graph()
        # each iteration visits ~4 nodes; leave generous headroom
        state: AgentState = {}
        try:
            graph.invoke(state, {"recursion_limit": 10 + self.max_iterations * 6})
        except Exception as exc:
            self.emit("error", {"message": f"{type(exc).__name__}: {exc}"})
            if getattr(self, "sandbox", None):
                self.sandbox.teardown()
            raise
        assert self.report is not None
        return self.report


class _FallbackGraph:
    def __init__(self, agent: RepoDoctorAgent):
        self.a = agent

    def invoke(self, state: dict, config: dict | None = None) -> dict:
        a = self.a
        for step in (a.analyze, a.provision, a.verify):
            state.update(step(state))
        while True:
            if a.route_after_verify(state) == "cleanroom":
                break
            state.update(a.diagnose(state))
            state.update(a.plan(state))
            if a.route_after_plan(state) == "cleanroom":
                break
            state.update(a.apply(state))
            state.update(a.verify(state))
        state.update(a.cleanroom(state))
        state.update(a.finalize(state))
        return state

"""Typed domain model shared by the agent, the API and the report."""
from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- #
# Verification ladder
# --------------------------------------------------------------------------- #
class Level(str, Enum):
    """Rungs of the verification ladder, ordered from weakest to strongest evidence."""

    INSTALL = "install"      # dependencies resolve and install, `pip check` is clean
    IMPORT = "import"        # every project module and third-party import loads
    START = "start"          # the entrypoint boots and stays alive / answers HTTP
    DATABASE = "database"    # the configured database is reachable and migrated
    TESTS = "tests"          # the test suite passes, with no tests lost
    DEPLOY = "deploy"        # Dockerfile / compose / cross-service config is consistent


LADDER_ORDER: list[Level] = [
    Level.INSTALL, Level.IMPORT, Level.START, Level.DATABASE, Level.TESTS, Level.DEPLOY,
]

LEVEL_LABELS = {
    Level.INSTALL: "Dependencies installed",
    Level.IMPORT: "Application imports",
    Level.START: "Application starts",
    Level.DATABASE: "Database connection works",
    Level.TESTS: "Tests pass",
    Level.DEPLOY: "Deployment configuration valid",
}


class Status(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"   # could not be evaluated because a prerequisite rung failed
    NA = "n/a"      # not applicable to this repository (e.g. no database)


class CheckResult(BaseModel):
    level: Level
    status: Status
    summary: str
    command: str | None = None
    exit_code: int | None = None
    log_tail: str = ""
    duration_s: float = 0.0
    details: dict[str, Any] = Field(default_factory=dict)


class LadderResult(BaseModel):
    checks: list[CheckResult]

    def get(self, level: Level) -> CheckResult | None:
        return next((c for c in self.checks if c.level == level), None)

    @property
    def proven_level(self) -> int:
        """Number of contiguous rungs, from the bottom, that are proven (PASS or N/A)."""
        n = 0
        for level in LADDER_ORDER:
            c = self.get(level)
            if c is None or c.status not in (Status.PASS, Status.NA):
                break
            n += 1
        return n

    @property
    def applicable(self) -> int:
        return sum(1 for c in self.checks if c.status != Status.NA)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.checks if c.status == Status.PASS)

    @property
    def all_green(self) -> bool:
        return all(c.status in (Status.PASS, Status.NA) for c in self.checks)

    @property
    def proves_running(self) -> bool:
        """Something actually ran: an import, a start or a test rung passed.

        Install alone proves nothing when there was nothing to install, and every other rung being
        "not applicable" usually means RepoDoctor could not find the code, not that it works.
        """
        return any(c.status == Status.PASS for c in self.checks
                   if c.level in (Level.IMPORT, Level.START, Level.TESTS))

    @property
    def verified(self) -> bool:
        return self.all_green and self.proves_running

    @property
    def first_failure(self) -> CheckResult | None:
        for level in LADDER_ORDER:
            c = self.get(level)
            if c and c.status == Status.FAIL:
                return c
        return None

    def scoreline(self) -> str:
        return " ".join(
            f"{c.level.value}={'✓' if c.status == Status.PASS else '✗' if c.status == Status.FAIL else '·' if c.status == Status.NA else '–'}"
            for c in self.checks
        )


# --------------------------------------------------------------------------- #
# Repository intelligence
# --------------------------------------------------------------------------- #
class EnvVar(BaseModel):
    name: str
    files: list[str] = Field(default_factory=list)
    has_default: bool = False
    default: str | None = None
    required: bool = True
    documented: bool = False   # appears in .env.example / .env.sample
    language: str = "python"


class DatabaseInfo(BaseModel):
    detected: bool = False
    drivers: list[str] = Field(default_factory=list)
    url_env: str | None = None
    default_url: str | None = None
    migration_tool: str | None = None        # alembic | sql | script | None
    migration_files: list[str] = Field(default_factory=list)
    expected_tables: list[str] = Field(default_factory=list)


class GraphNode(BaseModel):
    id: str
    kind: str  # local | external | stdlib
    file: str | None = None


class GraphEdge(BaseModel):
    source: str
    target: str


class RepoProfile(BaseModel):
    name: str
    ecosystems: list[str] = Field(default_factory=list)          # python, node
    python_requires: str | None = None
    # Folder holding the Python project when it is not the repo root (e.g. "backend" next to "frontend").
    python_root: str = ""
    node_engine: str | None = None
    manifests: list[str] = Field(default_factory=list)
    declared_deps: dict[str, str] = Field(default_factory=dict)   # normalized name -> spec
    used_imports: list[str] = Field(default_factory=list)         # third-party top-level imports
    undeclared_imports: dict[str, str] = Field(default_factory=dict)  # import -> suggested package
    local_modules: list[str] = Field(default_factory=list)
    importable_modules: list[str] = Field(default_factory=list)
    entrypoints: list[dict[str, Any]] = Field(default_factory=list)
    test_framework: str | None = None
    test_files: list[str] = Field(default_factory=list)
    static_test_count: int = 0
    # test_*.py files that are standalone scripts (own __main__ runner, no pytest): collecting them would run them.
    test_scripts: list[str] = Field(default_factory=list)
    env_vars: list[EnvVar] = Field(default_factory=list)
    database: DatabaseInfo = Field(default_factory=DatabaseInfo)
    deploy_files: list[str] = Field(default_factory=list)
    service_ports: dict[str, Any] = Field(default_factory=dict)
    graph_nodes: list[GraphNode] = Field(default_factory=list)
    graph_edges: list[GraphEdge] = Field(default_factory=list)
    file_count: int = 0
    loc: int = 0
    warnings: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Diagnosis & repair
# --------------------------------------------------------------------------- #
class FailureKind(str, Enum):
    MISSING_MODULE = "missing_module"
    UNDECLARED_IMPORT = "undeclared_import"
    NO_MATCHING_VERSION = "no_matching_version"
    DEPENDENCY_CONFLICT = "dependency_conflict"
    MISSING_ENV_VAR = "missing_env_var"
    DB_SCHEMA_MISSING = "db_schema_missing"
    DB_UNREACHABLE = "db_unreachable"
    PYTHON_VERSION = "python_version"
    PACKAGING_INVALID = "packaging_invalid"
    NODE_MISSING_MODULE = "node_missing_module"
    CONFIG_MISMATCH = "config_mismatch"
    DOCKERFILE_INVALID = "dockerfile_invalid"
    TEST_FAILURE = "test_failure"
    START_CRASH = "start_crash"
    UNKNOWN = "unknown"


class Diagnosis(BaseModel):
    kind: FailureKind
    level: Level
    message: str
    subject: str | None = None          # e.g. module/package/env var name
    evidence: str = ""                  # log excerpt that triggered the rule
    confidence: float = 0.9
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind.value}:{self.subject or self.message[:60]}"


class RepairAction(BaseModel):
    kind: str
    title: str
    rationale: str
    source: str = "rule"                 # rule | llm
    diagnosis: str | None = None
    file_edits: list[dict[str, Any]] = Field(default_factory=list)   # {path, op, ...}
    commands: list[str] = Field(default_factory=list)
    setup_commands: list[str] = Field(default_factory=list)          # recorded in the runbook
    sandbox_changes: dict[str, Any] = Field(default_factory=dict)    # e.g. {"python": "3.11"}
    confidence: float = 0.8

    @property
    def fingerprint(self) -> str:
        import hashlib
        import json

        payload = json.dumps(
            {"k": self.kind, "e": self.file_edits, "c": self.commands, "s": self.sandbox_changes},
            sort_keys=True, default=str,
        )
        return hashlib.sha1(payload.encode()).hexdigest()[:12]


class ActionOutcome(BaseModel):
    action: RepairAction
    applied: bool
    error: str | None = None
    command_logs: list[dict[str, Any]] = Field(default_factory=list)


class Iteration(BaseModel):
    index: int
    failing_level: Level | None
    diagnoses: list[Diagnosis]
    outcomes: list[ActionOutcome]
    ladder_after: LadderResult | None = None
    proven_before: int = 0
    proven_after: int = 0


class Report(BaseModel):
    run_id: str
    repo: str
    agent: str = "repodoctor"
    sandbox: str
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    profile: RepoProfile | None = None
    initial_ladder: LadderResult | None = None
    final_ladder: LadderResult | None = None       # clean-room result: the one that counts
    loop_ladder: LadderResult | None = None        # last result inside the agent's working sandbox
    cleanroom_log: list[dict[str, Any]] = Field(default_factory=list)
    iterations: list[Iteration] = Field(default_factory=list)
    patch: str = ""
    changed_files: list[str] = Field(default_factory=list)
    setup_commands: list[str] = Field(default_factory=list)
    unresolved: list[Diagnosis] = Field(default_factory=list)
    claim: str = ""                     # what the agent asserts, derived from evidence only
    claimed_success: bool = False
    verified_success: bool = False
    stop_reason: str = ""
    llm_calls: int = 0

    @property
    def reproducibility_gap(self) -> bool:
        """True when the working sandbox looked healthier than a clean rebuild."""
        if not self.loop_ladder or not self.final_ladder:
            return False
        return self.loop_ladder.passed > self.final_ladder.passed

    @property
    def duration_s(self) -> float:
        if not self.finished_at:
            return 0.0
        return (self.finished_at - self.started_at).total_seconds()

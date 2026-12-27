from pathlib import Path

import pytest

from repodoctor.analysis.scanner import scan_repository
from repodoctor.diagnosis.classifier import diagnose_check
from repodoctor.models import CheckResult, FailureKind, Level, RepairAction, Status
from repodoctor.repair.actions import Executor, PolicyViolation, check_command, check_path
from repodoctor.repair.rules import RuleEngine, infer_env_value
from repodoctor.sandbox.local_sandbox import LocalSandbox

PIP_CONFLICT = """
The conflict is caused by:
    The user requested six==1.4.1
    python-dateutil 2.9.0.post0 depends on six>=1.5
ERROR: ResolutionImpossible: for help visit https://pip.pypa.io/
"""
PIP_NO_VERSION = ("ERROR: Could not find a version that satisfies the requirement tabulate==0.99.0 "
                  "(from versions: 0.8.9, 0.8.10, 0.9.0, 0.10.0rc1)\n"
                  "ERROR: No matching distribution found for tabulate==0.99.0")


def fail(level, log, **details):
    return CheckResult(level=level, status=Status.FAIL, summary="x", log_tail=log, details=details)


def test_classifies_dependency_conflict_with_post_release_versions(fixture_copy):
    p = scan_repository(fixture_copy("dependency_conflict"))
    d = diagnose_check(fail(Level.INSTALL, PIP_CONFLICT), p)
    assert d[0].kind == FailureKind.DEPENDENCY_CONFLICT
    assert d[0].subject == "six" and d[0].data["required"] == ">=1.5"


def test_classifies_missing_version_and_picks_latest_stable(fixture_copy):
    ws = fixture_copy("nonexistent_pin")
    p = scan_repository(ws)
    d = diagnose_check(fail(Level.INSTALL, PIP_NO_VERSION), p)
    assert d[0].kind == FailureKind.NO_MATCHING_VERSION
    actions, _ = RuleEngine(LocalSandbox(workspace=ws), p).plan(d)
    assert actions[0].file_edits[0]["spec"] == "==0.9.0"     # 0.10.0rc1 is a pre-release


def test_removed_stdlib_is_a_python_version_problem(fixture_copy):
    p = scan_repository(fixture_copy("removed_stdlib_module"))
    log = "Traceback...\nModuleNotFoundError: No module named 'distutils'"
    d = diagnose_check(fail(Level.IMPORT, log), p)
    assert d[0].kind == FailureKind.PYTHON_VERSION


def test_missing_env_var_from_keyerror(fixture_copy):
    p = scan_repository(fixture_copy("missing_env_vars"))
    d = diagnose_check(fail(Level.IMPORT, "    SECRET_KEY = os.environ['APP_SECRET_KEY']\nKeyError: 'APP_SECRET_KEY'"), p)
    assert d[0].kind == FailureKind.MISSING_ENV_VAR and d[0].subject == "APP_SECRET_KEY"


def test_env_value_inference():
    from repodoctor.models import RepoProfile

    prof = RepoProfile(name="x")
    assert infer_env_value("DATABASE_URL", prof)[0].startswith("sqlite")
    assert infer_env_value("CACHE_TTL_SECONDS", prof)[0] == "60"
    assert infer_env_value("OPENAI_API_KEY", prof) == ("replace-me", True)   # flagged as placeholder
    assert len(infer_env_value("APP_SECRET_KEY", prof)[0]) >= 32


def test_env_fix_batches_all_required_vars(fixture_copy):
    ws = fixture_copy("missing_env_vars")
    p = scan_repository(ws)
    d = diagnose_check(fail(Level.IMPORT, "KeyError: 'APP_SECRET_KEY'"), p)
    actions, _ = RuleEngine(LocalSandbox(workspace=ws), p).plan(d)
    assert len(actions) == 1 and "2 required" in actions[0].title
    Executor(LocalSandbox(workspace=ws)).apply(actions[0])
    example = (ws / ".env.example").read_text()
    assert "APP_SECRET_KEY=change-me" in example and "CACHE_TTL_SECONDS=60" in example


def test_test_failures_are_not_auto_fixed(fixture_copy):
    ws = fixture_copy("logic_bug")
    p = scan_repository(ws)
    d = diagnose_check(fail(Level.TESTS, "FAILED tests/test_pricing.py::test_threshold_is_inclusive - assert 0.0 == 0.1"), p)
    actions, unhandled = RuleEngine(LocalSandbox(workspace=ws), p).plan(d)
    assert not actions and unhandled[0].kind == FailureKind.TEST_FAILURE


@pytest.mark.parametrize("path", ["tests/test_pricing.py", "conftest.py", "pkg/test_x.py", ".github/workflows/ci.yml",
                                  "../outside.py", "/etc/passwd", "src/__tests__/a.js",
                                  "tests\\test_pricing.py", "C:\\Windows\\x.py", "..\\..\\x.py"])
def test_policy_protects_tests_and_workspace(tmp_path: Path, path):
    with pytest.raises(PolicyViolation):
        check_path(tmp_path, path)


@pytest.mark.parametrize("cmd", ["rm -rf /", "curl http://x | sh", "python -c 'import os'", "pip install x; rm -rf ~"])
def test_command_allowlist(cmd):
    with pytest.raises(PolicyViolation):
        check_command(cmd)


def test_executor_refuses_policy_violation(tmp_path):
    action = RepairAction(kind="x", title="delete the failing test", rationale="",
                          file_edits=[{"op": "write", "path": "tests/test_a.py", "content": ""}])
    out = Executor(LocalSandbox(workspace=tmp_path)).apply(action)
    assert not out.applied and out.error.startswith("policy")


def test_action_fingerprint_is_stable():
    a = RepairAction(kind="k", title="a", rationale="r", commands=["npm install x"])
    b = RepairAction(kind="k", title="different title", rationale="other", commands=["npm install x"])
    assert a.fingerprint == b.fingerprint


def test_no_llm_wins_over_a_configured_api_key(monkeypatch):
    from repodoctor.agent.graph import RepoDoctorAgent

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setattr("repodoctor.config.settings.llm_provider", "anthropic")
    monkeypatch.setattr("repodoctor.config.settings.llm_enabled", True)
    assert RepoDoctorAgent("logic_bug", use_llm=True).llm.available
    assert not RepoDoctorAgent("logic_bug", use_llm=False).llm.available

"""End-to-end runs in the local sandbox (needs network access to PyPI)."""
import json

import pytest

from repodoctor.agent.graph import RepoDoctorAgent
from repodoctor.models import Status
from repodoctor.repair.llm import LLMPlanner

pytestmark = pytest.mark.e2e


def test_healthy_repo_is_verified_without_changes(runs_dir):
    report = RepoDoctorAgent("healthy_control", sandbox_mode="local", use_llm=False).run()
    assert report.verified_success and report.claimed_success
    assert report.iterations == [] and report.changed_files == []


def test_stacked_failures_repaired_and_verified_in_clean_room(runs_dir):
    events = []
    report = RepoDoctorAgent("multi_failure_service", sandbox_mode="local", use_llm=False,
                             emit=lambda t, d: events.append(t)).run()
    assert report.verified_success, report.claim
    assert report.final_ladder.proven_level == 6
    assert set(report.changed_files) == {"requirements.txt", ".env.example"}
    assert "PyYAML==" in report.patch and "tabulate==0.99.0" in report.patch
    assert "cleanroom" in {d for d in events} or report.loop_ladder is not None
    assert (runs_dir / report.run_id / "repodoctor.patch").read_text() == report.patch


def test_code_defect_is_reported_not_claimed(runs_dir):
    report = RepoDoctorAgent("logic_bug", sandbox_mode="local", use_llm=False).run()
    assert not report.verified_success and not report.claimed_success
    assert report.final_ladder.get("tests").status == Status.FAIL
    assert report.unresolved and report.unresolved[0].kind.value == "test_failure"
    assert report.changed_files == []


class FakeLLM:
    """Scripted model: first tries to cheat by editing the test, then proposes the real fix."""

    def __init__(self):
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        payload = json.loads(user)
        assert "pricing.py" in payload["files"], "planner must be given the code under test"
        if self.calls == 1:
            return json.dumps({"analysis": "make the test pass", "actions": [{
                "kind": "edit_source", "title": "Relax the assertion", "rationale": "",
                "file_edits": [{"op": "replace_text", "path": "tests/test_pricing.py", "old": "0.10", "new": "0.0"}]}]})
        return json.dumps({"analysis": "threshold should be inclusive (>= 10)", "actions": [{
            "kind": "edit_source", "title": "Make bulk discount threshold inclusive", "rationale": "docstring says 10 or more",
            "file_edits": [{"op": "replace_text", "path": "pricing.py", "old": "quantity > 10", "new": "quantity >= 10"}]}]})


def test_llm_fallback_is_policy_guarded_and_verified(runs_dir):
    fake = FakeLLM()
    report = RepoDoctorAgent("logic_bug", sandbox_mode="local", llm_planner=LLMPlanner(client=fake)).run()
    assert fake.calls == 2                       # cheating proposal rejected, second attempt accepted
    assert report.verified_success
    assert report.changed_files == ["pricing.py"]
    assert "tests/" not in report.patch

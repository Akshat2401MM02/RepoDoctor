import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("REPODOCTOR_SANDBOX", "local")
os.environ.setdefault("REPODOCTOR_USE_LLM", "0")

FIXTURES = Path(__file__).resolve().parents[2] / "benchmarks" / "fixtures"


@pytest.fixture
def fixture_copy(tmp_path):
    def _copy(name: str) -> Path:
        dst = tmp_path / name
        shutil.copytree(FIXTURES / name, dst, ignore=shutil.ignore_patterns("repodoctor.expect.json"))
        return dst
    return _copy


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    d = tmp_path / "runs"
    from repodoctor import config

    monkeypatch.setattr(config.settings, "runs_dir", d)
    return d

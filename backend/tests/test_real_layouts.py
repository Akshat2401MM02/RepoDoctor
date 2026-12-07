"""Layouts found in real repositories (first `bench --repos` run): pallets-style requirements/ locks,
git-derived versions, test extras and pytest's test-directory imports."""
from pathlib import Path

from repodoctor.analysis.manifests import (
    extras_for_tests,
    group_requirements_for_tests,
    install_requirement_files,
    requirement_kind,
    vcs_version_env,
)
from repodoctor.analysis.scanner import scan_repository
from repodoctor.repair.rules import _primary_manifest
from repodoctor.sandbox import LocalSandbox
from repodoctor.verify.ladder import VerificationLadder


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


FLIT = '[build-system]\nrequires = ["flit_core<4"]\nbuild-backend = "flit_core.buildapi"\n[project]\nname = "pkg"\nversion = "1.0"\n'
PALLETS = {
    "pyproject.toml": FLIT,
    "src/pkg/__init__.py": "",
    "requirements/build.txt": "build==1.2.2\n",
    "requirements/dev.txt": "pkg==0.9\npre-commit==4.0\npytest==8.3\n",
    "requirements/docs.txt": "sphinx==8.1\n",
    "requirements/tests.txt": "pytest==8.3\nfreezegun==1.5\n",
    "requirements/typing.txt": "mypy==1.13\n",
}


def install_cmd(root: Path) -> str:
    return VerificationLadder(LocalSandbox(workspace=root), scan_repository(root)).install_command()


def test_requirement_kind():
    kinds = {n: requirement_kind(Path(n)) for n in (
        "requirements.txt", "requirements/base.txt", "requirements-prod.txt", "requirements/tests.txt",
        "requirements-test.txt", "requirements_dev.txt", "requirements/dev.txt", "requirements/docs.txt",
        "requirements/typing.txt", "requirements/build.txt", "requirements-lint.txt")}
    assert kinds == {
        "requirements.txt": "runtime", "requirements/base.txt": "runtime", "requirements-prod.txt": "runtime",
        "requirements/tests.txt": "test", "requirements-test.txt": "test", "requirements_dev.txt": "dev",
        "requirements/dev.txt": "dev", "requirements/docs.txt": "aux", "requirements/typing.txt": "aux",
        "requirements/build.txt": "aux", "requirements-lint.txt": "aux"}


def test_pallets_layout_installs_project_and_tests_only(tmp_path):
    # dev.txt pins the project itself (pkg==0.9): installing it with `-e .` was an unsatisfiable conflict.
    cmd = install_cmd(write(tmp_path, PALLETS))
    assert cmd == "python -m pip install --no-input -r requirements/tests.txt -e ."


def test_dev_file_is_the_fallback_for_test_dependencies(tmp_path):
    write(tmp_path, {"requirements.txt": "flask\n", "requirements-dev.txt": "pytest\n", "app.py": ""})
    assert install_requirement_files(tmp_path, has_test_extras=False) == [tmp_path / "requirements.txt",
                                                                         tmp_path / "requirements-dev.txt"]
    assert install_requirement_files(tmp_path, has_test_extras=True) == [tmp_path / "requirements.txt"]


def test_test_extras_are_installed(tmp_path):
    write(tmp_path, {"pyproject.toml": FLIT + '[project.optional-dependencies]\ntests = ["freezegun"]\ndocs = ["sphinx"]\n',
                     "pkg/__init__.py": "", "requirements-dev.txt": "pre-commit\n"})
    assert extras_for_tests(tmp_path) == ["tests"]
    # Quoted for the sandbox's shell: '.[tests]' for sh, bare .[tests] for cmd.exe on Windows.
    target = LocalSandbox(workspace=tmp_path).quote(".[tests]")
    assert install_cmd(tmp_path) == f"python -m pip install --no-input -e {target}"


def test_dependency_group_is_installed(tmp_path):
    write(tmp_path, {"pyproject.toml": FLIT + '[dependency-groups]\ntest = ["pytest", {include-group = "cov"}]\ncov = ["pytest-cov"]\n',
                     "pkg/__init__.py": ""})
    assert group_requirements_for_tests(tmp_path) == ["pytest", "pytest-cov"]
    assert install_cmd(tmp_path) == "python -m pip install --no-input -e . -r .repodoctor/pyproject-deps.txt"
    assert (tmp_path / ".repodoctor/pyproject-deps.txt").read_text(encoding="utf-8") == "pytest\npytest-cov\n"


def test_vcs_version_env(tmp_path):
    hatch = ('[build-system]\nrequires = ["hatch-vcs", "hatchling"]\nbuild-backend = "hatchling.build"\n'
             '[project]\nname = "pkg"\ndynamic = ["version"]\n[tool.hatch.version]\nsource = "vcs"\n')
    write(tmp_path, {"pyproject.toml": hatch})
    assert vcs_version_env(tmp_path) == {"SETUPTOOLS_SCM_PRETEND_VERSION": "0.0.0"}
    # The sandbox passes it to every command; the repo's own .env still wins.
    assert LocalSandbox(workspace=tmp_path).runtime_env()["SETUPTOOLS_SCM_PRETEND_VERSION"] == "0.0.0"
    write(tmp_path, {".env": "SETUPTOOLS_SCM_PRETEND_VERSION=4.11.0\n"})
    assert LocalSandbox(workspace=tmp_path).runtime_env()["SETUPTOOLS_SCM_PRETEND_VERSION"] == "4.11.0"
    write(tmp_path, {"pyproject.toml": FLIT})  # static version: nothing to pretend
    assert vcs_version_env(tmp_path) == {}


def test_pytest_test_dir_modules_are_local(tmp_path):
    write(tmp_path, {**PALLETS,
                     "tests/test_pkg/__init__.py": "",
                     "tests/test_pkg/test_a.py": "from test_pkg.test_b import helper\nimport freezegun\n",
                     "tests/test_pkg/test_b.py": "def helper(): pass\n",
                     "tests/conftest.py": "import helpers\n",
                     "tests/helpers.py": "",
                     "docs/conf.py": "import pallets_sphinx_themes\n",
                     "noxfile.py": "import nox\n",
                     "setup.py": "from setuptools import setup\nsetup()\n"})
    p = scan_repository(tmp_path)
    assert p.used_imports == ["freezegun"]
    assert "test_pkg" not in p.undeclared_imports and "helpers" not in p.undeclared_imports
    for tooling in ("pallets_sphinx_themes", "nox", "setuptools"):
        assert tooling not in p.undeclared_imports


def test_new_dependencies_go_to_an_installed_file(tmp_path):
    write(tmp_path, PALLETS)
    # Previously requirements/build.txt, which the install step does not use.
    assert _primary_manifest(tmp_path) == "requirements.txt"
    write(tmp_path, {"requirements/base.txt": "flask\n"})
    assert _primary_manifest(tmp_path) == "requirements/base.txt"


def test_type_checking_imports_are_not_runtime_dependencies(tmp_path):
    write(tmp_path, {"requirements.txt": "", "pkg/__init__.py": (
        "import typing as t\nfrom typing import TYPE_CHECKING\n"
        "if t.TYPE_CHECKING:\n    import typing_extensions\n"
        "if TYPE_CHECKING:\n    from mypy_extensions import trait\nelse:\n    import attrs\n")})
    p = scan_repository(tmp_path)
    assert p.used_imports == ["attrs"]


# ------------------------------------------------- packages older than the interpreter (itsdangerous 2.2.0)
from repodoctor.diagnosis.classifier import diagnose_check  # noqa: E402
from repodoctor.models import CheckResult, FailureKind, Level, RepoProfile, Status  # noqa: E402
from repodoctor.repair.rules import RuleEngine  # noqa: E402
from repodoctor.sandbox.local_sandbox import exact_version, find_interpreter  # noqa: E402

FREEZEGUN_313 = CheckResult(level=Level.IMPORT, status=Status.FAIL, summary="1/3 imports failed", details={"results": [
    {"module": "freezegun", "kind": "third_party", "ok": False, "error_type": "AttributeError",
     "error": "module 'uuid' has no attribute '_load_system_functions'"},
    {"module": "pkg", "kind": "project", "ok": True},
    {"module": "lib", "kind": "third_party", "ok": False, "error_type": "AttributeError",
     "error": "module 'lib.core' has no attribute 'x'"}]})  # not stdlib: not version drift


def test_classifies_package_older_than_python():
    diags = [d for d in diagnose_check(FREEZEGUN_313, RepoProfile(name="x")) if d.kind == FailureKind.PYTHON_VERSION]
    assert [(d.subject, d.data["stdlib"]) for d in diags] == [("freezegun", "uuid")]


class FakeSandbox:
    kind = "local"

    def __init__(self, ws, current, installed):
        self.workspace, self.current, self.installed = ws, current, installed

    def interpreter_version(self):
        return self.current

    def can_switch_python(self, version):
        return version in self.installed


def _plan(tmp_path, python_requires, installed):
    write(tmp_path, {"requirements/tests.txt": "pytest==8.3\nfreezegun==1.4.0\n"})
    profile = RepoProfile(name="x", python_requires=python_requires)
    d = next(d for d in diagnose_check(FREEZEGUN_313, profile) if d.kind == FailureKind.PYTHON_VERSION)
    actions, _ = RuleEngine(FakeSandbox(tmp_path, "3.13", installed), profile).plan([d])
    return actions


def test_switches_to_newest_older_python_the_repo_allows(tmp_path):
    [a] = _plan(tmp_path, ">=3.8", {"3.11", "3.12"})
    assert a.kind == "switch_python" and a.sandbox_changes == {"python": "3.12"}
    [a] = _plan(tmp_path, ">=3.8,<3.12", {"3.11", "3.12"})
    assert a.sandbox_changes == {"python": "3.11"}


def test_unpins_when_no_older_python_is_available(tmp_path):
    [a] = _plan(tmp_path, ">=3.8", set())
    assert a.kind == "resolve_conflict"
    assert a.file_edits == [{"op": "set_requirement", "path": "requirements/tests.txt", "package": "freezegun", "spec": None}]


def test_exact_version():
    assert [exact_version(v) for v in ("3.10", "3.10.4", "==3.10.*", " 3.12 ", ">=3.8", None, "3")] == \
        ["3.10", "3.10", "3.10", "3.12", None, None, None]


def test_local_sandbox_switches_interpreter(tmp_path):
    import sys

    import pytest

    here = f"{sys.version_info[0]}.{sys.version_info[1]}"
    assert find_interpreter(here) == sys.executable and find_interpreter("2.1") is None
    other = next((v for v in ("3.15", "3.14", "3.13", "3.12", "3.11", "3.10")
                  if v != here and find_interpreter(v)), None)
    if not other:
        pytest.skip("only one Python installed")
    sb = LocalSandbox(workspace=write(tmp_path / "ws", {"app.py": ""}))
    try:
        assert sb.setup().ok and sb.interpreter_version() == here
        assert not sb.switch_python("2.1").ok
        assert sb.switch_python(other).ok and sb.interpreter_version() == other
        assert other in sb.describe()
        # The clean room is created with the switched version and must honour it.
        room = LocalSandbox(workspace=write(tmp_path / "room", {"app.py": ""}), python_version=other)
        assert room.setup().ok and room.interpreter_version() == other
        room.teardown()
    finally:
        sb.teardown()


def test_docker_sandbox_mounts_host_ca_bundle(tmp_path, monkeypatch):
    from repodoctor.sandbox import docker_sandbox as ds

    for var in ds.CA_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    assert ds.ca_args() == []
    monkeypatch.setenv("PIP_CERT", str(tmp_path / "missing.crt"))   # configured but absent: ignored
    assert ds.ca_args() == []
    ca = write(tmp_path, {"ca.crt": "-----BEGIN CERTIFICATE-----\n"}) / "ca.crt"
    monkeypatch.setenv("SSL_CERT_FILE", str(ca))
    args = ds.ca_args()
    assert args[:2] == ["-v", f"{ca}:{ds.CONTAINER_CA}:ro"]
    assert f"PIP_CERT={ds.CONTAINER_CA}" in args and not any("PROXY" in a.upper() for a in args)


def test_docker_images_have_a_compiler_by_default(monkeypatch):
    # Slim images lack gcc: markupsafe 3.0.2's no-compiler fallback build then fails, a false "broken repo".
    from repodoctor import config
    from repodoctor.sandbox.docker_sandbox import resolve_python_image

    assert resolve_python_image(">=3.9,<3.13") == "python:3.12"
    assert resolve_python_image("3.10", node=True) == "nikolaik/python-nodejs:python3.10-nodejs20"
    monkeypatch.setattr(config.settings, "docker_slim", True)
    assert resolve_python_image("3.10") == "python:3.10-slim"


def _start_probe(tmp_path, app_src, wait, grace):
    import json
    import socket
    import subprocess
    import sys

    from repodoctor.verify.probes import START_PROBE

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    write(tmp_path, {"app.py": app_src, ".repodoctor/start_probe.py": START_PROBE})
    out = subprocess.run([sys.executable, ".repodoctor/start_probe.py", f'"{sys.executable}" app.py', str(wait), str(port),
                          str(grace)], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                         env={**__import__("os").environ, "PORT": str(port)}).stdout
    return json.loads(out.split("@@REPODOCTOR@@", 1)[1])


SLOW_SERVER = ("import os, time\nfrom http.server import HTTPServer, BaseHTTPRequestHandler\ntime.sleep(3)\n"
               "class H(BaseHTTPRequestHandler):\n    def do_GET(self):\n        self.send_response(200); self.end_headers()\n"
               "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n")


def test_start_probe_gives_a_slow_server_time_but_not_a_dead_one(tmp_path):
    # A server needing 3s answers within the grace period; it used to be reported as "never answered HTTP".
    ok = _start_probe(tmp_path / "slow", SLOW_SERVER, wait=1, grace=20)
    assert ok["http_status"] == 200 and ok["waited_s"] < 15
    assert _start_probe(tmp_path / "nograce", SLOW_SERVER, wait=1, grace=0)["http_status"] is None
    crash = _start_probe(tmp_path / "crash", "raise SystemExit(3)\n", wait=1, grace=20)
    assert crash["exit_code"] == 3 and crash["waited_s"] < 5   # a dead server does not wait for the grace period

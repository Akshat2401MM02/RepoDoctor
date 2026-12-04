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
    assert install_cmd(tmp_path) == "python -m pip install --no-input -e '.[tests]'"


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

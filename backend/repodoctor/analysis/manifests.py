"""Parsers for dependency manifests (requirements.txt, pyproject.toml, setup.py, package.json)."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from .import_map import normalize

REQ_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$")


def parse_requirement(line: str) -> tuple[str, str] | None:
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith(("-", "git+", "http://", "https://", ".")):
        return None
    line = line.split(";", 1)[0].strip()
    m = REQ_LINE.match(line)
    if not m:
        return None
    return m.group(1), m.group(3).strip()


def requirements_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in ("requirements*.txt", "requirements/*.txt"):
        found.extend(sorted(root.glob(pattern)))
    return found


PY_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile")
# Folders whose own requirements are for tooling, not for the application.
NOT_PROJECT_DIRS = {"docs", "doc", "examples", "example", "tests", "test", "benchmarks", "scripts", "tools",
                    "node_modules", "venv", "env"}
BACKEND_DIR_NAMES = ("backend", "server", "api", "app", "service", "src")


def has_python_manifest(d: Path) -> bool:
    return any((d / m).is_file() for m in PY_MANIFESTS) or bool(requirements_files(d))


def find_python_root(root: Path) -> str:
    """The folder holding the Python project, relative to `root`: "" for the root itself.

    Full-stack repositories often keep the API in backend/ (with its own requirements.txt and flat
    imports such as `from models import User`) next to frontend/. That code only runs with backend/
    as the working directory, so installs, imports, start, database and tests all run from there.
    """
    if has_python_manifest(root):
        return ""
    found = [d for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith(".")
             and d.name.lower() not in NOT_PROJECT_DIRS and has_python_manifest(d)]
    if len(found) == 1:
        return found[0].name
    named = [d for d in found if d.name.lower() in BACKEND_DIR_NAMES]
    return named[0].name if len(named) == 1 else ""


def parse_requirements(path: Path, _seen: set[Path] | None = None) -> dict[str, str]:
    seen = _seen or set()
    if path in seen or not path.exists():
        return {}
    seen.add(path)
    deps: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw.strip()
        if stripped.startswith(("-r ", "--requirement ")):
            inc = stripped.split(maxsplit=1)[1]
            deps.update(parse_requirements((path.parent / inc).resolve(), seen))
            continue
        parsed = parse_requirement(raw)
        if parsed:
            deps[normalize(parsed[0])] = parsed[1]
    return deps


def parse_pyproject(path: Path) -> tuple[dict[str, str], str | None, bool]:
    """Returns (deps, requires_python, is_installable)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}, None, False
    deps: dict[str, str] = {}
    project = data.get("project", {})
    for spec in project.get("dependencies", []) or []:
        parsed = parse_requirement(spec)
        if parsed:
            deps[normalize(parsed[0])] = parsed[1]
    for group in (project.get("optional-dependencies", {}) or {}).values():
        for spec in group:
            parsed = parse_requirement(spec)
            if parsed:
                deps.setdefault(normalize(parsed[0]), parsed[1])
    poetry = data.get("tool", {}).get("poetry", {})
    for name, spec in (poetry.get("dependencies", {}) or {}).items():
        if name.lower() == "python":
            continue
        deps[normalize(name)] = spec if isinstance(spec, str) else ""
    requires_python = project.get("requires-python") or (poetry.get("dependencies", {}) or {}).get("python")
    installable = "build-system" in data and bool(project or poetry)
    return deps, requires_python, installable


def parse_setup_py(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"install_requires\s*=\s*\[(.*?)\]", text, re.S)
    deps: dict[str, str] = {}
    if m:
        for item in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)):
            parsed = parse_requirement(item)
            if parsed:
                deps[normalize(parsed[0])] = parsed[1]
    return deps


def parse_package_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}


# ------------------------------------------------------------ install selection
TEST_TOKENS = {"test", "tests", "testing"}
DEV_TOKENS = {"dev", "develop", "development"}
AUX_TOKENS = {"doc", "docs", "typing", "types", "mypy", "lint", "linting", "style", "format", "build", "release",
              "precommit", "pre", "tox", "ci", "bench", "benchmark", "benchmarks"}


def requirement_kind(path: Path) -> str:
    """runtime | test | dev | aux, from the file name (requirements-docs.txt, requirements/tests.txt, ...)."""
    tokens = set(re.split(r"[^a-z0-9]+", path.stem.lower())) - {"requirements", "requirement", "reqs", ""}
    if tokens & TEST_TOKENS:
        return "test"
    if tokens & DEV_TOKENS:
        return "dev"
    if tokens & AUX_TOKENS:
        return "aux"
    return "runtime"


def _load_pyproject(root: Path) -> dict:
    try:
        return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}


def extras_for_tests(root: Path) -> list[str]:
    """[project.optional-dependencies] groups meant for running the tests."""
    extras = (_load_pyproject(root).get("project", {}) or {}).get("optional-dependencies", {}) or {}
    return sorted(e for e in extras if normalize(e) in TEST_TOKENS)


def group_requirements_for_tests(root: Path) -> list[str]:
    """PEP 735 [dependency-groups] meant for the tests, flattened (include-group resolved)."""
    groups = _load_pyproject(root).get("dependency-groups", {}) or {}
    by_norm = {normalize(k): v for k, v in groups.items()}

    def flatten(name: str, seen: set[str]) -> list[str]:
        if name in seen:
            return []
        seen.add(name)
        out: list[str] = []
        for item in by_norm.get(name, []):
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict) and "include-group" in item:
                out.extend(flatten(normalize(item["include-group"]), seen))
        return out

    reqs: list[str] = []
    for name in sorted(by_norm):
        if name in TEST_TOKENS:
            reqs.extend(r for r in flatten(name, set()) if r not in reqs)
    return reqs


def install_requirement_files(root: Path, has_test_extras: bool) -> list[Path]:
    """The requirements files a developer would install to run the project and its tests.

    Docs, typing, lint and build locks are skipped: they are not needed to run anything, and
    full "dev" locks often pin the project itself (a conflict with installing it from source).
    A dev file is used only when it is the sole source of test dependencies.
    """
    reqs = requirements_files(root)
    kinds = {r: requirement_kind(r) for r in reqs}
    runtime = [r for r in reqs if kinds[r] == "runtime"]
    tests = [r for r in reqs if kinds[r] == "test"]
    dev = [r for r in reqs if kinds[r] == "dev"]
    chosen = runtime + (tests or ([] if has_test_extras else dev))
    if not chosen and not (root / "pyproject.toml").exists() and not (root / "setup.py").exists():
        chosen = reqs  # unusual names only: installing something beats installing nothing
    return chosen


# ------------------------------------------------------------ VCS-derived version
SCM_ENV_VERSION = "0.0.0"


def vcs_version_env(root: Path) -> dict[str, str]:
    """Environment that lets a project whose version comes from git tags build without `.git`.

    RepoDoctor copies repositories without their history (and the clean room rebuilds from the patch
    alone), so setuptools-scm / hatch-vcs / pdm-scm / poetry-dynamic-versioning cannot read a tag.
    """
    data = _load_pyproject(root)
    if not data:
        return {}
    tool = data.get("tool", {}) or {}
    requires = " ".join(str(r) for r in (data.get("build-system", {}) or {}).get("requires", []) or []).lower()
    dynamic = "version" in ((data.get("project", {}) or {}).get("dynamic") or [])
    env: dict[str, str] = {}
    if dynamic and ("setuptools_scm" in tool or "setuptools-scm" in requires or "setuptools_scm" in requires
                    or "hatch-vcs" in requires or (tool.get("hatch", {}) or {}).get("version", {}).get("source") == "vcs"):
        env["SETUPTOOLS_SCM_PRETEND_VERSION"] = SCM_ENV_VERSION
    if dynamic and (tool.get("pdm", {}) or {}).get("version", {}).get("source") == "scm":
        env["PDM_BUILD_SCM_VERSION"] = SCM_ENV_VERSION
    if (tool.get("poetry-dynamic-versioning", {}) or {}).get("enable"):
        env["POETRY_DYNAMIC_VERSIONING_BYPASS"] = SCM_ENV_VERSION
    return env

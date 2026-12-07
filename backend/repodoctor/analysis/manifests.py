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
        # A uv workspace root only lists its members (and dev tooling): the application is the single member.
        ws = (_load_pyproject(root).get("tool", {}) or {}).get("uv", {}).get("workspace", {}) or {}
        members = [m for m in ws.get("members", []) if "*" not in m and has_python_manifest(root / m)]
        if len(members) == 1 and not (_load_pyproject(root).get("project", {}) or {}).get("dependencies") \
                and not requirements_files(root):
            return members[0].strip("/")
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


EXTRAS_RE = re.compile(r"(?<![\w.\[-])([A-Za-z0-9][A-Za-z0-9._-]*)\[([A-Za-z0-9_, -]+)\]")


def requested_extras(paths: list[Path]) -> dict[str, set[str]]:
    """Extras requested anywhere in these manifests: `PyJWT[crypto]` -> {"pyjwt": {"crypto"}}."""
    out: dict[str, set[str]] = {}
    for path in paths:
        if not path.is_file():
            continue
        if path.name == "pyproject.toml":
            poetry = (_load_pyproject(path.parent).get("tool", {}) or {}).get("poetry", {}) or {}
            for name, spec in {**(poetry.get("dependencies", {}) or {}), **poetry_dev_dependencies(poetry)}.items():
                if isinstance(spec, dict) and spec.get("extras"):
                    out.setdefault(normalize(name), set()).update(e.lower() for e in spec["extras"])
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.split("#", 1)[0]
            if line.lstrip().startswith("["):  # a TOML table header, not a requirement
                continue
            for m in EXTRAS_RE.finditer(line):
                out.setdefault(normalize(m.group(1)), set()).update(
                    e.strip().lower() for e in m.group(2).split(",") if e.strip())
    return out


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
    for name, spec in poetry_dev_dependencies(poetry).items():
        deps.setdefault(normalize(name), spec if isinstance(spec, str) else "")
    requires_python = project.get("requires-python") or (poetry.get("dependencies", {}) or {}).get("python")
    installable = "build-system" in data and bool(project or poetry)
    return deps, requires_python, installable


def poetry_dev_dependencies(poetry: dict) -> dict:
    """Poetry's dev dependencies: the legacy [tool.poetry.dev-dependencies] table and every dependency group."""
    out = dict(poetry.get("dev-dependencies", {}) or {})
    for group in (poetry.get("group", {}) or {}).values():
        out.update((group or {}).get("dependencies", {}) or {})
    return out


def poetry_spec_to_pep508(spec: str) -> str:
    """Poetry's version syntax as a pip specifier: ^1.2.3 -> >=1.2.3,<2.0.0; ~1.2 -> >=1.2,<1.3; 1.2 -> ==1.2."""
    spec = (spec or "").strip()
    if spec in ("", "*"):
        return ""
    if re.match(r"^[<>=!~]", spec) and not spec.startswith("~") or spec.startswith("~="):
        return spec.replace(" ", "")
    m = re.fullmatch(r"([\^~])\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)", spec)
    if m:
        op, parts = m.group(1), [m.group(2), m.group(3), m.group(4)]
        nums = [int(x) for x in parts if x is not None]
        lower = ".".join(x for x in parts if x is not None) + m.group(5)
        if op == "^":
            i = next((k for k, n in enumerate(nums) if n != 0), len(nums) - 1)
        else:
            i = 1 if len(nums) > 1 else 0
        upper = nums[: i + 1]
        upper[-1] += 1
        return f">={lower},<{'.'.join(map(str, upper))}"
    if re.fullmatch(r"\d+(\.\d+)*", spec):
        return f"=={spec}"
    return spec.replace(" ", "")


def poetry_locked_versions(root: Path) -> dict[str, str]:
    """Package versions pinned in poetry.lock, by normalized name."""
    lock = root / "poetry.lock"
    if not lock.is_file():
        return {}
    try:
        data = tomllib.loads(lock.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {normalize(p["name"]): str(p["version"]) for p in data.get("package", []) or []
            if isinstance(p, dict) and p.get("name") and p.get("version")}


def poetry_requirements(root: Path, include_dev: bool = True) -> list[str]:
    """Poetry dependencies as pip requirement lines (path and git dependencies are left out).

    A version in poetry.lock wins over the range in pyproject.toml: `poetry install` installs the lock, and the
    newest release a caret range allows can break the project (fastapi-realworld: pytest-cov ^3.0 resolved to a
    release its pinned pytest rejects).
    """
    poetry = (_load_pyproject(root).get("tool", {}) or {}).get("poetry", {}) or {}
    locked = poetry_locked_versions(root)
    items = dict(poetry.get("dependencies", {}) or {})
    if include_dev:
        items.update(poetry_dev_dependencies(poetry))
    out = []
    for name, spec in items.items():
        if name.lower() == "python":
            continue
        extras = ""
        if isinstance(spec, dict):
            if not {"path", "git", "url"}.isdisjoint(spec):
                continue
            extras = f"[{','.join(spec['extras'])}]" if spec.get("extras") else ""
            spec = spec.get("version", "")
        elif isinstance(spec, list):  # multiple constraints by marker: take the first
            spec = (spec[0] or {}).get("version", "") if spec and isinstance(spec[0], dict) else ""
        pin = locked.get(normalize(name))
        out.append(f"{name}{extras}=={pin}" if pin else f"{name}{extras}{poetry_spec_to_pep508(str(spec))}")
    return out


def poetry_builds_a_package(root: Path) -> bool:
    """Whether `pip install .` can build this Poetry project: package mode on, and a package to ship."""
    poetry = (_load_pyproject(root).get("tool", {}) or {}).get("poetry", {}) or {}
    if not poetry or poetry.get("package-mode") is False:
        return False
    if poetry.get("packages"):
        return True
    name = normalize(poetry.get("name", "")).replace("-", "_")
    return bool(name) and ((root / name).is_dir() or (root / "src" / name).is_dir() or (root / f"{name}.py").is_file())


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

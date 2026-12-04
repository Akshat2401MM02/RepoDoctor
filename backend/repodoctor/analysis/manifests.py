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

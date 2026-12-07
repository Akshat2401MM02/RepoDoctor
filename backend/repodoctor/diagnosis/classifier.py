"""Turns raw failure evidence into typed, actionable diagnoses.

Rules are ordered and deterministic, so every diagnosis is explainable: the
report shows the exact log excerpt that triggered it. Anything no rule
recognises becomes UNKNOWN and is handed to the LLM planner (if configured).
"""
from __future__ import annotations

import re
import sys

from ..analysis.import_map import REMOVED_STDLIB
from ..models import CheckResult, Diagnosis, FailureKind, Level, RepoProfile, Status


def _excerpt(text: str, match: re.Match, radius: int = 2) -> str:
    lines = text.splitlines()
    pos = text[: match.start()].count("\n")
    return "\n".join(lines[max(0, pos - radius): pos + radius + 1])


BUILD_TOOLS = {
    "pg_config": "PostgreSQL's client headers (libpq-dev / postgresql-devel, which provide pg_config)",
    "mysql_config": "MySQL's client headers (libmysqlclient-dev / default-libmysqlclient-dev)",
}


def _missing_build_dependency(log: str) -> tuple[str, re.Match] | None:
    """What a failed C build is missing from the machine: a header (`fatal error: x.h: No such file`) or a tool."""
    m = re.search(r"fatal error: ([\w./+-]+\.h): No such file or directory", log)
    if m:
        header = m.group(1)
        for tool, what in BUILD_TOOLS.items():
            if header.startswith(tool) or (tool == "pg_config" and header in ("libpq-fe.h", "postgres_ext.h")):
                return what, m
        if header.startswith("Python.h"):
            return "Python's development headers (python3-dev)", m
        return f"the system header {header} (from a -dev / -devel package)", m
    m = re.search(r"\b(pg_config|mysql_config) (?:executable )?not found", log)
    if m:
        return BUILD_TOOLS[m.group(1)], m
    m = re.search(r"error: command '([\w./-]*(?:gcc|cc|clang|g\+\+))' failed: No such file", log) or \
        re.search(r"\b(gcc|cc|clang|g\+\+): (?:command )?not found", log)
    if m:
        return "a C compiler (e.g. build-essential)", m
    return None


def _build_output(log: str, pkg: str, failed: list[str]) -> str:
    """The part of a pip log that is `pkg`'s own build, or the whole log when only `pkg` failed to build."""
    if len(failed) == 1:
        return log
    starts = [(m.start(), m.group(1)) for m in re.finditer(r"Building wheel for ([A-Za-z0-9][\w.-]*)", log)]
    for k, (i, name) in enumerate(starts):
        if name.lower() == pkg.lower():
            end = next((j for j, n in starts[k + 1:] if n.lower() != pkg.lower()), len(log))
            return log[i:end]
    return ""


def _pin_predates(spec: str | None, available: list[str]) -> bool:
    """True for `==1.7.4` when only 1.8.0+ is offered: the release exists, just not for this Python."""
    from packaging.version import InvalidVersion, Version

    m = re.fullmatch(r"==\s*([\w.]+)", (spec or "").strip())
    if not m or not available:
        return False
    try:
        pinned = Version(m.group(1))
        return all(Version(v) > pinned for v in available)
    except InvalidVersion:
        return False


def diagnose_check(check: CheckResult, profile: RepoProfile) -> list[Diagnosis]:
    if check.status != Status.FAIL:
        return []
    log = check.log_tail or ""
    out: list[Diagnosis] = []
    seen: set[str] = set()

    def add(d: Diagnosis) -> None:
        if d.key not in seen:
            seen.add(d.key)
            out.append(d)

    lvl = check.level

    # ---- dependency resolution ---------------------------------------------
    for m in re.finditer(r"(?:No matching distribution found for|Could not find a version that satisfies the requirement)\s+([A-Za-z0-9._-]+)\s*([=<>!~][^\s(]*)?(?:\s*\(from versions:\s*([^)]*)\))?", log):
        versions = [v.strip() for v in (m.group(3) or "").split(",") if v.strip() and v.strip() != "none"]
        older = _pin_predates(m.group(2), versions)
        msg = (f"{m.group(1)}{m.group(2)} has no release for this Python: every version available here is newer, "
               "so the pin predates this interpreter" if older else f"no release of {m.group(1)} matches '{m.group(2) or ''}'")
        add(Diagnosis(kind=FailureKind.NO_MATCHING_VERSION, level=lvl, subject=m.group(1), message=msg,
                      evidence=_excerpt(log, m), data={"spec": m.group(2), "available": versions, "pin_predates_python": older}))
    if "ResolutionImpossible" in log or "conflicting dependencies" in log:
        user_pins = re.findall(r"The user requested ([A-Za-z0-9._-]+)([=<>!~][^\s]+)", log)
        needs = re.findall(r"([A-Za-z0-9._-]+) \S+ depends on ([A-Za-z0-9._-]+)([^\s]*)", log)
        for pkg, spec in user_pins:
            constraint = next((c for _, dep, c in needs if dep.lower() == pkg.lower() and c), "")
            if any(dep.lower() == pkg.lower() for _, dep, _ in needs):
                m = re.search(re.escape(f"The user requested {pkg}"), log)
                add(Diagnosis(kind=FailureKind.DEPENDENCY_CONFLICT, level=lvl, subject=pkg,
                              message=f"pinned {pkg}{spec} conflicts with a dependency requiring {pkg}{constraint}",
                              evidence=_excerpt(log, m, 4) if m else log[-600:],
                              data={"pinned": spec, "required": constraint}))
    for m in re.finditer(r"^([A-Za-z0-9._-]+) \S+ has requirement ([A-Za-z0-9._-]+)([^,]+), but you have \S+ ([\d.]+)", log, re.M):
        add(Diagnosis(kind=FailureKind.DEPENDENCY_CONFLICT, level=lvl, subject=m.group(2),
                      message=f"{m.group(1)} needs {m.group(2)}{m.group(3)} but {m.group(4)} is installed",
                      evidence=_excerpt(log, m), data={"required": m.group(3).strip(), "installed": m.group(4)}))
    # ---- a pinned release older than the interpreter ------------------------
    # PyPI has wheels for a release only for the Pythons that existed when it came out. On a newer
    # interpreter pip falls back to compiling the source distribution, which for C extensions (greenlet,
    # numpy, psycopg2, PyMuPDF) fails. The package is fine; the interpreter is too new for the pin.
    built: list[str] = []
    for m in re.finditer(r"Failed to build installable wheels[^\n]*\n[^\n]*?╰─>\s*([^\n]+)", log):
        built += [x.strip() for x in m.group(1).split(",")]
    built += re.findall(r"(?:Failed building wheel for|Could not build wheels for) ([A-Za-z0-9][\w.-]*)", log)
    for m in re.finditer(r"^(?:ERROR: )?Failed to build (?!installable\b)([A-Za-z0-9][\w.-]*(?: [A-Za-z0-9][\w.-]*)*)", log, re.M):
        built += m.group(1).split()  # pip lists every failed build on one line
    built += re.findall(r"error while generating package metadata\.?\s*\n[^\n]*?╰─>\s*([A-Za-z0-9][\w.-]*)", log)
    built += re.findall(r"Building wheel for ([A-Za-z0-9][\w.-]*) \(pyproject\.toml\) did not run successfully", log)
    declared = {re.sub(r"[-_.]+", "-", k).lower(): v for k, v in profile.declared_deps.items()}
    # A build that stops on a missing system header or tool is this machine's gap, not the pin's: psycopg2 is
    # compiled on every Python and needs libpq's headers (pg_config.h), whatever the interpreter.
    failed = list(dict.fromkeys(b for b in built if b and not b.startswith(("'", "file:"))))
    for pkg in failed:
        norm = re.sub(r"[-_.]+", "-", pkg).lower()
        spec = declared.get(norm, "")
        m = re.search(rf"(?:Failed[^\n]*|Building wheel for|╰─>)[^\n]*\b{re.escape(pkg)}\b", log)
        evidence = _excerpt(log, m, 3) if m else log[-1200:]
        # The missing header must come from this package's own build output, and an exact pin that predates the
        # interpreter is the likelier cause: on an older Python a wheel installs and nothing is compiled
        # (microblog: psycopg2-binary==2.9.9 on 3.13; greenlet was blamed for psycopg2's pg_config.h).
        system = None if spec.strip().startswith("==") else _missing_build_dependency(_build_output(log, pkg, failed))
        if system:
            what, sm = system
            binary = " (or depend on psycopg2-binary, which ships compiled)" if norm == "psycopg2" else ""
            add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject=pkg, confidence=0.85,
                          message=f"{pkg} is compiled from source during install and needs {what}, which this machine "
                                  f"does not have: install it{binary}",
                          evidence=_excerpt(log, sm, 3) + "\n" + evidence,
                          data={"reason": "system_build_dependency", "package": pkg, "spec": spec, "environment": True}))
            continue
        pinned = spec.strip().startswith("==")
        add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject=pkg, confidence=0.75,
                      message=f"{pkg}{spec} has no prebuilt wheel for this Python and failed to compile from source"
                              + ("; the pinned release predates this interpreter" if pinned else ""),
                      evidence=evidence, data={"reason": "no_wheel", "package": pkg, "spec": spec}))
    # ---- the project's own packaging -----------------------------------------
    m = re.search(r"Multiple top-level packages discovered in a flat-layout: \[([^\]]*)\]", log)
    if m:
        found = [x.strip(" '\"") for x in m.group(1).split(",") if x.strip()]
        add(Diagnosis(kind=FailureKind.PACKAGING_INVALID, level=lvl, subject="pyproject.toml",
                      message=f"pyproject.toml cannot be built: setuptools finds several top-level packages ({', '.join(found)}) "
                              "and refuses to guess which to ship",
                      evidence=_excerpt(log, m, 2), data={"packages": found}))

    m = re.search(r"requires a different Python: ([\d.]+) not in '([^']+)'", log)
    if m:
        add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject="python",
                      message=f"Python {m.group(2)} (the project requires it; this machine runs {m.group(1)} and has "
                              "no matching interpreter installed)",
                      evidence=_excerpt(log, m),
                      data={"required": m.group(2), "have": m.group(1), "environment": True}))

    # ---- third-party package older than the interpreter ---------------------
    # e.g. freezegun 1.4 calls uuid._load_system_functions, removed in Python 3.13: the pinned release
    # predates this Python. That is version drift, not a missing module or a code defect.
    if lvl == Level.IMPORT:
        for r in check.details.get("results", []):
            if r.get("ok") or r.get("kind") != "third_party":
                continue
            err = f"{r.get('error_type')}: {r.get('error')}"
            m = re.search(r"module '([\w.]+)' has no attribute '(\w+)'|cannot import name '(\w+)' from '([\w.]+)'", err)
            stdlib = ((m.group(1) or m.group(4)) or "").split(".")[0] if m else ""
            if stdlib not in sys.stdlib_module_names:
                continue
            pkg = r["module"].split(".")[0]
            attr = m.group(2) or m.group(3)
            add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject=pkg, confidence=0.7,
                          message=f"installed '{pkg}' predates this Python: it uses {stdlib}.{attr}, which this "
                                  f"interpreter no longer provides",
                          evidence=err[:600], data={"reason": "package_too_old", "stdlib": stdlib, "attribute": attr}))

    # ---- missing modules ----------------------------------------------------
    for m in re.finditer(r"(?:ModuleNotFoundError|ImportError): No module named '([\w.]+)'", log):
        mod = m.group(1)
        top = mod.split(".")[0]
        if top in REMOVED_STDLIB:
            add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject=top,
                          message=f"'{top}' was removed from the standard library in Python {REMOVED_STDLIB[top]}",
                          evidence=_excerpt(log, m), data={"removed_in": REMOVED_STDLIB[top]}))
        elif top in {x.split(".")[0] for x in profile.local_modules}:
            add(Diagnosis(kind=FailureKind.UNKNOWN, level=lvl, subject=mod, confidence=0.5,
                          message=f"project module '{mod}' cannot be imported (packaging / sys.path issue)",
                          evidence=_excerpt(log, m)))
        else:
            add(Diagnosis(kind=FailureKind.MISSING_MODULE, level=lvl, subject=top,
                          message=f"module '{top}' is imported but not installed", evidence=_excerpt(log, m)))
    # zoneinfo reads the OS time-zone database, which Windows does not have: there it needs the `tzdata` package
    # (python.org documents it as the fallback source). Code that works on a Linux server fails to import here.
    m = re.search(r"ZoneInfoNotFoundError: .*?No time zone found with key ([\w/+-]+)", log)
    if m:
        add(Diagnosis(kind=FailureKind.MISSING_MODULE, level=lvl, subject="tzdata",
                      message=f"time zone '{m.group(1)}' not found: this platform has no system time-zone database, "
                              "so zoneinfo needs the 'tzdata' package",
                      evidence=_excerpt(log, m), data={"package": "tzdata"}))
    for m in re.finditer(r"Cannot find module '([^'./][^']*)'", log):
        spec = m.group(1)
        name = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
        add(Diagnosis(kind=FailureKind.NODE_MISSING_MODULE, level=lvl, subject=name,
                      message=f"node module '{name}' is required but not installed", evidence=_excerpt(log, m)))

    # ---- environment variables ---------------------------------------------
    env_names = {e.name for e in profile.env_vars}
    for m in re.finditer(r"KeyError: '([A-Z][A-Z0-9_]*)'", log):
        name = m.group(1)
        if name in env_names or "environ" in log:
            add(Diagnosis(kind=FailureKind.MISSING_ENV_VAR, level=lvl, subject=name,
                          message=f"required environment variable {name} is not set", evidence=_excerpt(log, m)))
    for m in re.finditer(r"\b([A-Z][A-Z0-9_]{2,})\b[^\n]{0,40}\b(?:is not set|not set|must be set|is required|missing)", log):
        if m.group(1) in env_names:
            add(Diagnosis(kind=FailureKind.MISSING_ENV_VAR, level=lvl, subject=m.group(1),
                          message=f"required environment variable {m.group(1)} is not set", evidence=_excerpt(log, m)))
    for m in re.finditer(r"no database URL: (\w+) is not set", log):
        add(Diagnosis(kind=FailureKind.MISSING_ENV_VAR, level=lvl, subject=m.group(1),
                      message=f"database URL variable {m.group(1)} is not set", evidence=_excerpt(log, m)))

    # ---- database -----------------------------------------------------------
    for m in re.finditer(r"(?:no such table: (\w+)|relation \"(\w+)\" does not exist|schema not migrated: missing tables \[([^\]]*)\])", log):
        tables = [t.strip(" '\"") for t in (m.group(3) or m.group(1) or m.group(2) or "").split(",") if t.strip()]
        add(Diagnosis(kind=FailureKind.DB_SCHEMA_MISSING, level=lvl, subject=",".join(tables) or "schema",
                      message=f"database schema not migrated (missing: {', '.join(tables)})",
                      evidence=_excerpt(log, m), data={"tables": tables}))
    unreachable = list(re.finditer(r"(?:cannot reach ([\w.-]+):(\d+)|Connection refused|could not connect to server)", log))
    if any(m.group(1) for m in unreachable):  # "cannot reach db:5432: Connection refused" is one failure, not two
        unreachable = [m for m in unreachable if m.group(1)]
    for m in unreachable[:3]:
        host, port = m.group(1), m.group(2)
        kind = {"5432": "PostgreSQL", "3306": "MySQL", "27017": "MongoDB", "6379": "Redis"}.get(port or "", "database")
        where = f" at {host}:{port}" if host else ""
        add(Diagnosis(kind=FailureKind.DB_UNREACHABLE, level=lvl, subject=host or "database",
                      message=f"a running {kind} server{where} (none is reachable from this machine; start one, "
                              "e.g. with the repository's docker compose)",
                      evidence=_excerpt(log, m), data={"host": host, "port": port, "environment": True}))

    # ---- deploy / config ----------------------------------------------------
    if lvl == Level.DEPLOY:
        for p in check.details.get("problems", []):
            kind = FailureKind.CONFIG_MISMATCH if p["issue"] == "port_mismatch" else FailureKind.DOCKERFILE_INVALID
            add(Diagnosis(kind=kind, level=lvl, subject=f"{p['file']}:{p.get('ref', p['issue'])}",
                          message=p["message"], evidence=p["message"], data=p))

    # ---- syntax errors usually mean wrong interpreter ------------------------
    m = re.search(r"SyntaxError: (.+)", log)
    if m and not out:
        add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject="syntax", confidence=0.4,
                      message=f"SyntaxError ({m.group(1).strip()}) - code may target a different Python version",
                      evidence=_excerpt(log, m)))

    # ---- test failures (code defects, not environment) ----------------------
    if lvl == Level.TESTS and not out:
        failed = re.findall(r"^FAILED ([^\s]+)(?: - (.*))?$", log, re.M)
        if "not collected" in check.summary:
            add(Diagnosis(kind=FailureKind.TEST_FAILURE, level=lvl, subject="collection",
                          message=check.summary, evidence=log[-1500:]))
        for test_id, reason in failed or [("suite", check.summary)]:
            add(Diagnosis(kind=FailureKind.TEST_FAILURE, level=lvl, subject=test_id, confidence=0.7,
                          message=f"{test_id} fails: {reason or 'see log'} - likely a code defect, not an environment problem",
                          evidence=log[-2500:]))

    if lvl == Level.START and check.details.get("port_in_use"):
        add(Diagnosis(kind=FailureKind.START_CRASH, level=lvl, subject="port", message=f"a free port: {check.summary}",
                      evidence=check.summary, data={"environment": True}))
    if lvl == Level.START and not out:
        add(Diagnosis(kind=FailureKind.START_CRASH, level=lvl, subject=str(check.details.get("entry", {}).get("file")),
                      message=check.summary, evidence=log[-2000:], confidence=0.5))

    if not out:
        add(Diagnosis(kind=FailureKind.UNKNOWN, level=lvl, message=check.summary, evidence=log[-2500:], confidence=0.3))
    return out


def static_diagnoses(profile: RepoProfile) -> list[Diagnosis]:
    """Problems visible before running anything: undeclared imports, undocumented required env vars."""
    out = []
    for imp, pkg in profile.undeclared_imports.items():
        if imp.startswith("node:"):
            out.append(Diagnosis(kind=FailureKind.NODE_MISSING_MODULE, level=Level.INSTALL, subject=pkg,
                                 message=f"'{pkg}' is required in source but missing from package.json",
                                 evidence="static analysis (require/import scan)", confidence=0.85))
        elif imp in REMOVED_STDLIB:
            continue  # handled at runtime: depends on the sandbox interpreter
        else:
            out.append(Diagnosis(kind=FailureKind.UNDECLARED_IMPORT, level=Level.INSTALL, subject=imp,
                                 message=f"'import {imp}' is used but '{pkg}' is not declared in any manifest",
                                 evidence="static analysis (AST import scan)", data={"package": pkg}, confidence=0.85))
    return out

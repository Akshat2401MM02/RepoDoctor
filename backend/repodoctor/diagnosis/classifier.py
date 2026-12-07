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
        add(Diagnosis(kind=FailureKind.NO_MATCHING_VERSION, level=lvl, subject=m.group(1),
                      message=f"no release of {m.group(1)} matches '{m.group(2) or ''}'",
                      evidence=_excerpt(log, m), data={"spec": m.group(2), "available": versions}))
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
    m = re.search(r"requires a different Python: ([\d.]+) not in '([^']+)'", log)
    if m:
        add(Diagnosis(kind=FailureKind.PYTHON_VERSION, level=lvl, subject="python",
                      message=f"package requires Python {m.group(2)}, sandbox has {m.group(1)}",
                      evidence=_excerpt(log, m), data={"required": m.group(2), "have": m.group(1)}))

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
    for m in re.finditer(r"(?:cannot reach ([\w.-]+):(\d+)|Connection refused|could not connect to server)", log):
        add(Diagnosis(kind=FailureKind.DB_UNREACHABLE, level=lvl, subject=m.group(1) or "database",
                      message="database server is not reachable", evidence=_excerpt(log, m),
                      data={"host": m.group(1), "port": m.group(2)}))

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

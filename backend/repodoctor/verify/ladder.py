"""The verification ladder.

"Claiming a project works" and "proving it works" are different things. A
naive agent stops when `pip install` exits 0. RepoDoctor instead climbs six
rungs, each backed by a command executed in the sandbox and its evidence:

    1 install   dependencies resolve and `pip check` is clean
    2 import    every project module + third-party import actually loads
    3 start     the entrypoint boots and stays alive / answers HTTP
    4 database  the configured DB is reachable and the schema is migrated
    5 tests     the test suite passes AND no tests were silently lost
    6 deploy    Dockerfile / compose / cross-service config is consistent

A rung that cannot be evaluated because a prerequisite failed is SKIP, not
FAIL, so the score never over- or under-claims.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

from ..config import settings
from ..models import CheckResult, LadderResult, Level, RepoProfile, Status
from ..sandbox.base import CommandResult, Sandbox
from .probes import DB_PROBE, IMPORT_PROBE, MARKER, START_PROBE

PREREQ: dict[Level, list[Level]] = {
    Level.INSTALL: [],
    Level.IMPORT: [Level.INSTALL],
    Level.START: [Level.IMPORT],
    Level.DATABASE: [Level.INSTALL],
    Level.TESTS: [Level.IMPORT],
    Level.DEPLOY: [],
}


def _parse_marker(result: CommandResult):
    for line in reversed(result.stdout.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except json.JSONDecodeError:
                return None
    return None


# Base images whose default command does not run an application (a shell or a REPL). Service images (postgres,
# nginx, redis, ...) ship their own CMD, so a Dockerfile that only adds config to them needs none.
GENERIC_BASES = {"python", "node", "alpine", "debian", "ubuntu", "busybox", "scratch", "golang", "openjdk",
                 "eclipse-temurin", "ruby", "php", "centos", "fedora", "amazonlinux", "rust", "bun", "oven/bun"}


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _final_base_needs_cmd(instrs: list[str]) -> bool:
    stages: dict[str, str] = {}
    base = ""
    for line in instrs:
        parts = line.split()
        if parts and parts[0].upper() == "FROM":
            args = [a for a in parts[1:] if not a.startswith("--")]
            if not args:
                continue
            image = args[0]
            base = stages.get(image.lower(), image)  # FROM builder: the stage's own base
            if len(args) >= 3 and args[1].upper() == "AS":
                stages[args[2].lower()] = base
    name = base.split("@")[0].rsplit(":", 1)[0].lower().removeprefix("docker.io/").removeprefix("library/")
    return name in GENERIC_BASES or name.split("/")[-1] in GENERIC_BASES


class VerificationLadder:
    def __init__(self, sandbox: Sandbox, profile: RepoProfile, start_wait: float = 4.0,
                 command_timeout: int = 600, on_check: Callable[[CheckResult], None] | None = None):
        self.sb = sandbox
        self.profile = profile
        self.ws = sandbox.workspace
        self.start_wait = start_wait
        self.timeout = command_timeout
        self.on_check = on_check
        (self.ws / ".repodoctor").mkdir(exist_ok=True)

    # ------------------------------------------------------------------ utils
    def _probe_path(self, name: str, content: str) -> str:
        (self.ws / ".repodoctor" / name).write_text(content, encoding="utf-8")
        return f"{self.sb.workdir}/.repodoctor/{name}"

    def _result(self, level: Level, status: Status, summary: str, res: CommandResult | None = None,
                **details) -> CheckResult:
        return CheckResult(
            level=level, status=status, summary=summary,
            command=res.command if res else None, exit_code=res.exit_code if res else None,
            log_tail=res.tail(80) if res else details.pop("log", ""),
            duration_s=round(res.duration_s, 2) if res else 0.0, details=details,
        )

    # ------------------------------------------------------------------- run
    def run(self, levels: list[Level] | None = None) -> LadderResult:
        self.profile_refresh()
        checks: dict[Level, CheckResult] = {}
        runners = {
            Level.INSTALL: self.check_install, Level.IMPORT: self.check_import,
            Level.START: self.check_start, Level.DATABASE: self.check_database,
            Level.TESTS: self.check_tests, Level.DEPLOY: self.check_deploy,
        }
        for level in levels or list(runners):
            blocked = [p for p in PREREQ[level] if p in checks and checks[p].status in (Status.FAIL, Status.SKIP)]
            if blocked:
                check = CheckResult(level=level, status=Status.SKIP,
                                    summary=f"blocked: {', '.join(b.value for b in blocked)} not proven")
            else:
                try:
                    check = runners[level]()
                except Exception as exc:  # a probe bug must never be reported as a pass
                    check = CheckResult(level=level, status=Status.FAIL, summary=f"probe error: {exc}")
            checks[level] = check
            if self.on_check:
                self.on_check(check)
        return LadderResult(checks=list(checks.values()))

    def profile_refresh(self) -> None:
        """Manifests may have been edited by a repair; re-read cheap facts."""
        from ..analysis.scanner import scan_repository

        fresh = scan_repository(self.ws)
        self.profile.declared_deps = fresh.declared_deps
        self.profile.undeclared_imports = fresh.undeclared_imports
        self.profile.manifests = fresh.manifests
        self.profile.service_ports = fresh.service_ports
        self.profile.deploy_files = fresh.deploy_files

    # ---------------------------------------------------------------- install
    def install_command(self) -> str | None:
        """One resolver pass over what a developer installs to run the project and its tests.

        Runtime and test requirements files plus the project itself with its test extras (or PEP 735
        test group). Docs/typing/lint/build locks are left out: see install_requirement_files.
        """
        from ..analysis.manifests import (
            extras_for_tests,
            group_requirements_for_tests,
            install_requirement_files,
            parse_pyproject,
            poetry_builds_a_package,
            poetry_requirements,
        )

        ws, parts = self.ws, []
        # pip runs from the repository root: paths name the project folder (-r backend/requirements.txt,
        # -e backend), and pip resolves a file's own `-r` includes relative to that file.
        prel = self.profile.python_root
        pr = ws / prel
        if "python" in self.profile.ecosystems:
            has_pyproject = (pr / "pyproject.toml").exists()
            extras = extras_for_tests(pr) if has_pyproject else []
            group = group_requirements_for_tests(pr) if has_pyproject else []
            reqs = [r.relative_to(ws).as_posix() for r in install_requirement_files(pr, bool(extras or group))]
            # Leave out files another chosen file already pulls in with -r.
            top = [r for r in reqs if not any(
                f"-r {Path(r).name}" in (ws / o).read_text(encoding="utf-8", errors="replace") for o in reqs if o != r)]
            pip_args = " ".join(f"-r {self.sb.quote(r)}" for r in top)
            extra_reqs: list[str] = list(group)
            if has_pyproject or (pr / "setup.py").exists():
                deps, _, installable = parse_pyproject(pr / "pyproject.toml") if has_pyproject else ({}, None, False)
                poetry = has_pyproject and "[tool.poetry" in (pr / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
                if poetry and not (pr / "setup.py").exists() and not poetry_builds_a_package(pr):
                    # A Poetry *application* (no package to build): `poetry install` would install its dependencies
                    # only; `pip install -e .` fails to build. Install what Poetry would, as pip requirements.
                    extra_reqs = poetry_requirements(pr) + extra_reqs
                elif installable or (pr / "setup.py").exists():
                    where = prel or "."
                    target = f"{where}[{','.join(extras)}]" if extras else where
                    pip_args += f" -e {self.sb.quote(target) if extras or prel else target}"
                elif deps:
                    import tomllib

                    data = tomllib.loads((pr / "pyproject.toml").read_text(encoding="utf-8", errors="replace"))
                    project = data.get("project", {})
                    extra_reqs = list(project.get("dependencies", [])) + [
                        r for e in extras for r in project.get("optional-dependencies", {}).get(e, [])] + extra_reqs
            if extra_reqs:
                (ws / ".repodoctor" / "pyproject-deps.txt").write_text("\n".join(extra_reqs) + "\n", encoding="utf-8")
                pip_args += " -r .repodoctor/pyproject-deps.txt"
            if pip_args.strip():
                parts.append(f"python -m pip install --no-input {pip_args.strip()}")
        if "node" in self.profile.ecosystems:
            parts.append("npm install --no-audit --no-fund --loglevel=error")
        return " && ".join(parts) if parts else None

    def check_install(self) -> CheckResult:
        cmd = self.install_command()
        if not cmd:
            return CheckResult(level=Level.INSTALL, status=Status.PASS,
                               summary="no dependency manifest; nothing to install",
                               details={"manifests": []})
        res = self.sb.run(cmd, timeout=self.timeout)
        if not res.ok:
            return self._result(Level.INSTALL, Status.FAIL, "dependency installation failed", res)
        if "python" in self.profile.ecosystems:
            chk = self.sb.run("python -m pip check", timeout=120)
            if not chk.ok and not self._broken_beyond_harness(chk.stdout + chk.stderr):
                return self._result(Level.INSTALL, Status.PASS, "dependencies installed and consistent (pip check only "
                                    "flags RepoDoctor's own pytest, which the project does not use)", res)
            if not chk.ok:
                return self._result(Level.INSTALL, Status.FAIL,
                                    "installed, but `pip check` reports broken requirements", chk,
                                    install_exit_code=res.exit_code)
        return self._result(Level.INSTALL, Status.PASS, "dependencies installed and consistent", res)

    def _broken_beyond_harness(self, output: str) -> bool:
        """Whether `pip check` reports a problem in the project's own dependencies.

        The sandbox installs pytest to run tests. In a project that does not declare pytest, a conflict between that
        pytest (or its own dependencies) and the project's pins is a RepoDoctor artifact, not a broken project.
        """
        from ..analysis.import_map import normalize

        declared = {normalize(d) for d in self.profile.declared_deps}
        harness = {"pytest", "pluggy", "iniconfig"} - declared
        for line in output.splitlines():
            m = re.match(r"([A-Za-z0-9][\w.-]*) \S+ (?:has requirement|requires) ", line)
            if line.strip() and not (m and normalize(m.group(1)) in harness):
                return True
        return False

    # ----------------------------------------------------------------- import
    def check_import(self) -> CheckResult:
        targets: list[tuple[str, str]] = []
        for imp in self.profile.used_imports:
            if imp.startswith("node:"):
                continue
            targets.append(("third_party", imp))
        for mod in self.profile.importable_modules:
            targets.append(("project", mod))
        node_targets = [i.removeprefix("node:") for i in self.profile.used_imports if i.startswith("node:")]
        if not targets and not node_targets:
            return CheckResult(level=Level.IMPORT, status=Status.NA, summary="no importable modules found")
        failures, results, res = [], [], None
        if targets:
            (self.ws / ".repodoctor" / "import_targets.json").write_text(json.dumps(targets), encoding="utf-8")
            probe = self._probe_path("import_probe.py", IMPORT_PROBE)
            res = self.sb.run(self.sb.in_project(
                f"python {self.sb.quote(probe)} {self.sb.quote(self.sb.workdir + '/.repodoctor/import_targets.json')}"),
                timeout=300, env=self._django_env())
            data = _parse_marker(res)
            if data is None:
                return self._result(Level.IMPORT, Status.FAIL, "import probe crashed", res)
            results = data
            failures = [r for r in data if not r["ok"]]
        for pkg in node_targets:
            r = self.sb.run(f"node -e {self.sb.quote(f'require({json.dumps(pkg)})')}", timeout=60)
            ok = r.ok
            results.append({"module": pkg, "kind": "node", "ok": ok, **({} if ok else {
                "error_type": "NodeModuleError", "error": r.tail(5), "traceback": r.tail(12)})})
            if not ok:
                failures.append(results[-1])
        log = "\n\n".join(f"[{f['kind']}] {f['module']}: {f.get('error_type')}: {f.get('error')}\n{f.get('traceback', '')}" for f in failures)
        details = {"results": results, "ok": len(results) - len(failures), "total": len(results)}
        if failures:
            named = "; ".join(f"{f['module']} ({f.get('error_type')}: {str(f.get('error') or '').splitlines()[0][:80] if f.get('error') else ''})"
                              for f in failures[:3]) + ("; …" if len(failures) > 3 else "")
            r = self._result(Level.IMPORT, Status.FAIL, f"{len(failures)}/{len(results)} imports failed: {named}", res, **details)
            r.log_tail = log[-8000:]
            return r
        return self._result(Level.IMPORT, Status.PASS, f"all {len(results)} imports load", res, **details)

    def _django_env(self) -> dict[str, str]:
        """The settings module manage.py sets, so the import probe can configure Django the same way."""
        if not any(i.split(".")[0] == "django" for i in self.profile.used_imports):
            return {}
        var = next((e for e in self.profile.env_vars if e.name == "DJANGO_SETTINGS_MODULE" and e.default), None)
        if not var or self.sb.runtime_env().get("DJANGO_SETTINGS_MODULE"):
            return {}
        return {"DJANGO_SETTINGS_MODULE": var.default}

    # ------------------------------------------------------------------ start
    def check_start(self) -> CheckResult:
        entries = self.profile.entrypoints
        if not entries:
            return CheckResult(level=Level.START, status=Status.NA, summary="no runnable entrypoint detected")
        entry = dict(sorted(entries, key=lambda e: {"server": 0, "node": 1, "script": 2}.get(e["kind"], 3))[0])
        if entry.get("probe_port"):
            # RepoDoctor picks the port for commands it builds: a free one, so parallel runs never answer each other.
            free = _free_port()
            entry["command"] = entry["command"].replace(str(entry["port"]), str(free))
            entry["port"] = free
        probe = self._probe_path("start_probe.py", START_PROBE)
        wait = self.start_wait * (2 if entry["kind"] == "server" else 1)
        port = entry.get("port")
        grace = settings.start_probe_grace_seconds if port else 0
        in_project = entry["kind"] != "node"  # npm start runs from the repository root
        cmd = f"python {self.sb.quote(probe)} {self.sb.quote(entry['command'])} {wait} {port or 'none'} {grace}"
        res = self.sb.run(self.sb.in_project(cmd) if in_project else cmd, timeout=int(wait + grace) + 60)
        data = _parse_marker(res)
        if data is None:
            return self._result(Level.START, Status.FAIL, "start probe crashed", res, entry=entry)
        details = {"entry": entry, **{k: v for k, v in data.items() if k != "output"}}
        log = data.get("output", "")
        if data.get("port_in_use"):
            status, summary = Status.FAIL, (f"not checked: port {port} is already in use by another process, so a reply "
                                            "could not be attributed to this app")
        elif data["http_status"]:
            status, summary = Status.PASS, f"`{entry['command']}` answered HTTP {data['http_status']} on :{port}"
        elif data["alive"] and not port:
            status, summary = Status.PASS, f"`{entry['command']}` running for {wait:.0f}s without crashing"
        elif data["alive"] and port:
            status, summary = Status.FAIL, f"process alive but never answered HTTP on :{port} within {data.get('waited_s', wait)}s"
        elif data["exit_code"] == 0:
            status, summary = Status.PASS, f"`{entry['command']}` ran to completion (exit 0)"
        else:
            status, summary = Status.FAIL, f"`{entry['command']}` crashed with exit code {data['exit_code']}"
        r = self._result(Level.START, status, summary, None, **details)
        r.command, r.exit_code, r.log_tail = entry["command"], data["exit_code"], log[-8000:]
        return r

    # --------------------------------------------------------------- database
    def check_database(self) -> CheckResult:
        db = self.profile.database
        if not db.detected:
            return CheckResult(level=Level.DATABASE, status=Status.NA, summary="no database usage detected")
        var = next((e for e in self.profile.env_vars if e.name == db.url_env), None)
        if not db.default_url and not (db.url_env and self.sb.runtime_env().get(db.url_env)) and (
                var is None or var.has_default):
            # The app builds its URL at runtime (f"sqlite:///{BASE_DIR}/app.db"): it has a database, but which one
            # is not knowable without running it. Say so instead of failing it for a variable it does not need.
            what = f"{db.url_env} defaults to a value computed in code" if var else "no database URL setting was found"
            return CheckResult(level=Level.DATABASE, status=Status.NA,
                               summary=f"not checked: {what}, so the database it connects to is unknown")
        (self.ws / ".repodoctor" / "db.json").write_text(db.model_dump_json(), encoding="utf-8")
        probe = self._probe_path("db_probe.py", DB_PROBE)
        res = self.sb.run(self.sb.in_project(
            f"python {self.sb.quote(probe)} {self.sb.quote(self.sb.workdir + '/.repodoctor/db.json')}"), timeout=60)
        data = _parse_marker(res) or {"ok": False, "error": "db probe crashed"}
        if data.get("ok"):
            tables = data.get("tables") or []
            return self._result(Level.DATABASE, Status.PASS,
                                f"{data.get('backend')} reachable, {len(tables)} table(s) present", res, **data)
        r = self._result(Level.DATABASE, Status.FAIL, data.get("error") or "database check failed", res, **data)
        r.log_tail = (data.get("error") or "") + "\n" + r.log_tail
        return r

    # ------------------------------------------------------------------ tests
    def check_tests(self) -> CheckResult:
        fw = self.profile.test_framework
        if fw == "npm" and not self.profile.test_files:
            res = self.sb.run("npm test --silent", timeout=self.timeout)
            return self._result(Level.TESTS, Status.PASS if res.ok else Status.FAIL,
                                "npm test passed" if res.ok else "npm test failed", res)
        if fw != "pytest":
            n = len(self.profile.test_scripts)
            summary = (f"no pytest suite: {n} test script(s) run on their own (python test_x.py) were not checked"
                       if n else "no test suite found")
            return CheckResult(level=Level.TESTS, status=Status.NA, summary=summary)
        junit = self.ws / ".repodoctor" / "junit.xml"
        junit.unlink(missing_ok=True)
        # With standalone test scripts around, name the real test files so pytest never imports (runs) a script.
        targets = ""
        if self.profile.test_scripts:
            prefix = f"{self.profile.python_root}/" if self.profile.python_root else ""
            targets = " " + " ".join(self.sb.quote(f.removeprefix(prefix)) for f in self.profile.test_files)
        res = self.sb.run(self.sb.in_project(
            f"python -m pytest -q --tb=short -p no:cacheprovider --junitxml={self.sb.quote(self.sb.workdir + '/.repodoctor/junit.xml')}"
            + targets), timeout=self.timeout)
        counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        if junit.exists():
            try:
                root = ET.parse(junit).getroot()
                suites = [root] if root.tag == "testsuite" else list(root)
                for s in suites:
                    for k in counts:
                        counts[k] += int(s.get(k, 0))
            except ET.ParseError:
                pass
        counts["passed"] = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
        counts["static_expected"] = self.profile.static_test_count
        if res.exit_code == 5 and self.profile.static_test_count == 0:
            return self._result(Level.TESTS, Status.NA, "no tests collected", res, **counts)
        # Anti-reward-hacking guard: a "green" run that silently dropped tests is not a pass.
        lost = self.profile.static_test_count - counts["tests"]
        if res.ok and lost > 0:
            return self._result(Level.TESTS, Status.FAIL,
                                f"suite green but {lost} test(s) were not collected", res, **counts)
        if res.ok:
            return self._result(Level.TESTS, Status.PASS,
                                f"{counts['passed']} passed, {counts['skipped']} skipped", res, **counts)
        return self._result(Level.TESTS, Status.FAIL,
                            f"{counts['failures']} failed, {counts['errors']} errors, {counts['passed']} passed", res, **counts)

    # ----------------------------------------------------------------- deploy
    def check_deploy(self) -> CheckResult:
        problems, checked = [], []
        ws = self.ws
        for f in self.profile.deploy_files:
            name = Path(f).name.lower()
            path = ws / f
            if name.startswith("dockerfile"):
                checked.append(f)
                problems += self._lint_dockerfile(path, f)
            elif name.endswith((".yml", ".yaml")) and "compose" in name:
                checked.append(f)
                problems += self._lint_compose(path, f)
            elif name == "procfile":
                checked.append(f)
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    for py in re.findall(r"([\w./-]+\.py)\b", line):
                        if not (ws / py).exists():
                            problems.append({"file": f, "issue": "missing_file", "ref": py,
                                             "message": f"{f} runs {py}, which does not exist"})
        backend = self.profile.service_ports.get("backend")
        refs = self.profile.service_ports.get("frontend_api_refs", [])
        if refs:
            checked.append("frontend↔backend config")
        if backend and refs:
            for ref in refs:
                if ref["port"] != backend:
                    problems.append({"file": ref["file"], "line": ref["line"], "issue": "port_mismatch",
                                     "ref": ref["url"], "expected_port": backend, "found_port": ref["port"],
                                     "message": f"{ref['file']}:{ref['line']} points the frontend at port "
                                                f"{ref['port']} but the backend listens on {backend}"})
        if not checked:
            return CheckResult(level=Level.DEPLOY, status=Status.NA, summary="no deployment configuration found")
        log = "\n".join(p["message"] for p in problems)
        if problems:
            first = problems[0]["message"].splitlines()[0][:140]
            more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
            return CheckResult(level=Level.DEPLOY, status=Status.FAIL, summary=f"{first}{more}",
                               log_tail=log, details={"problems": problems, "checked": checked})
        return CheckResult(level=Level.DEPLOY, status=Status.PASS,
                           summary=f"validated {', '.join(checked)}", details={"checked": checked})

    def _build_contexts(self, rel: str) -> list[Path]:
        """Where `docker build` may run for this Dockerfile: the context docker-compose names for it, else its own
        folder or the repository root (`docker build -f backend/Dockerfile .` is as common as `cd backend`)."""
        out: list[Path] = []
        try:
            import yaml
        except ImportError:
            yaml = None
        for f in self.profile.deploy_files:
            if yaml is None or "compose" not in Path(f).name.lower():
                continue
            try:
                data = yaml.safe_load((self.ws / f).read_text(encoding="utf-8", errors="replace")) or {}
            except Exception:
                continue
            for svc in (data.get("services") or {}).values():
                build = svc.get("build") if isinstance(svc, dict) else None
                if not build:
                    continue
                ctx = build if isinstance(build, str) else build.get("context", ".")
                dockerfile = "Dockerfile" if isinstance(build, str) else build.get("dockerfile", "Dockerfile")
                base = (self.ws / f).parent / ctx
                if (base / dockerfile).resolve() == (self.ws / rel).resolve():
                    out.append(base)
        return out or [(self.ws / rel).parent, self.ws]

    def _lint_dockerfile(self, path: Path, rel: str) -> list[dict]:
        problems, contexts = [], self._build_contexts(rel)
        ctx = contexts[0]
        lines = [l.strip() for l in path.read_text(encoding="utf-8", errors="replace").splitlines()]
        instrs = [l for l in lines if l and not l.startswith("#")]
        if not any(l.upper().startswith("FROM ") for l in instrs):
            problems.append({"file": rel, "issue": "no_from", "message": f"{rel} has no FROM instruction"})
        for i, line in enumerate(lines, 1):
            up = line.upper()
            if up.startswith(("COPY ", "ADD ")) and "--FROM" not in up:
                args = [a for a in shlex.split(line, posix=True)[1:] if not a.startswith("--")]
                for src in args[:-1]:
                    if src.startswith(("http://", "https://", "$")):
                        continue
                    if not any(glob.glob(str(c / src)) for c in contexts):
                        problems.append({"file": rel, "line": i, "issue": "copy_missing", "ref": src, "dest": args[-1],
                                         "message": f"{rel}:{i} copies '{src}', which does not exist in the build context"})
            if up.startswith(("CMD", "ENTRYPOINT")):
                for py in re.findall(r"([\w./-]+\.py)\b", line):
                    if not (ctx / py).exists() and not glob.glob(str(ctx / "**" / py), recursive=True):
                        problems.append({"file": rel, "line": i, "issue": "cmd_missing", "ref": py,
                                         "message": f"{rel}:{i} starts '{py}', which does not exist"})
        if not any(l.upper().startswith(("CMD", "ENTRYPOINT")) for l in instrs) and _final_base_needs_cmd(instrs):
            problems.append({"file": rel, "issue": "no_cmd", "message": f"{rel} has no CMD or ENTRYPOINT"})
        return problems

    def _lint_compose(self, path: Path, rel: str) -> list[dict]:
        try:
            import yaml
        except ImportError:
            return []
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
        except Exception as exc:
            return [{"file": rel, "issue": "yaml", "message": f"{rel} is not valid YAML: {exc}"}]
        problems = []
        for name, svc in (data.get("services") or {}).items():
            build = svc.get("build") if isinstance(svc, dict) else None
            ctx = build if isinstance(build, str) else (build or {}).get("context") if isinstance(build, dict) else None
            if ctx and not (path.parent / ctx).exists():
                problems.append({"file": rel, "issue": "build_ctx", "message": f"service '{name}' build context '{ctx}' does not exist"})
            env_files = svc.get("env_file") if isinstance(svc, dict) else None
            for ef in [env_files] if isinstance(env_files, str) else (env_files or []):
                ef = ef if isinstance(ef, str) else ef.get("path", "")
                if ef and not (path.parent / ef).exists() and os.path.basename(ef) != ".env":
                    problems.append({"file": rel, "issue": "env_file", "message": f"service '{name}' env_file '{ef}' does not exist"})
        return problems

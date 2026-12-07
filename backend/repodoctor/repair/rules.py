"""Deterministic repair strategies, one per failure kind.

Rules are tried before the LLM: they are free, fast, reproducible and cover the
long tail of "it doesn't run on my machine" problems. Each returns a
declarative `RepairAction` (or None when the rule does not apply).
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from packaging.version import InvalidVersion, Version

from ..analysis.import_map import declared_provider, normalize, package_for_import
from ..analysis.manifests import parse_requirement, requirement_kind, requirements_files
from ..models import Diagnosis, FailureKind, RepairAction, RepoProfile
from ..sandbox.base import Sandbox, load_dotenv

SHIMS = {"distutils": "setuptools", "imghdr": "standard-imghdr", "telnetlib": "standard-telnetlib",
         "cgi": "legacy-cgi", "pipes": "standard-pipes", "asynchat": "pyasyncore", "asyncore": "pyasyncore",
         "smtpd": "aiosmtpd"}


def _primary_manifest(ws: Path, project: str = "") -> str:
    """The manifest new dependencies go in, relative to `ws`; `project` is the Python project's folder."""
    pr = ws / project
    reqs = requirements_files(pr)
    main = next((r for r in reqs if r.name == "requirements.txt"), None)
    if main:
        return main.relative_to(ws).as_posix()
    if (pr / "pyproject.toml").exists() and re.search(r"^dependencies\s*=|^\[tool\.poetry\.dependencies\]",
                                                    (pr / "pyproject.toml").read_text(encoding="utf-8", errors="replace"), re.M):
        return (Path(project) / "pyproject.toml").as_posix()
    # Only a file the install step actually uses (never docs/build/typing locks).
    prod = [r for r in reqs if requirement_kind(r) == "runtime"]
    if prod:
        return prod[0].relative_to(ws).as_posix()
    return (Path(project) / "requirements.txt").as_posix()


def _manifest_declaring(ws: Path, package: str, project: str = "") -> str | None:
    pr = ws / project
    candidates = [*requirements_files(pr)] + ([pr / "pyproject.toml"] if (pr / "pyproject.toml").exists() else [])
    for path in candidates:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            text = raw.strip().strip('",')
            parsed = parse_requirement(text)
            if parsed and normalize(parsed[0]) == normalize(package):
                return path.relative_to(ws).as_posix()
    return None


def _latest_stable(versions: list[str]) -> str | None:
    good = []
    for v in versions:
        try:
            pv = Version(v)
        except InvalidVersion:
            continue
        if not pv.is_prerelease and not pv.is_devrelease:
            good.append(pv)
    return str(max(good)) if good else None


def _nearest_stable(versions: list[str]) -> str | None:
    good = []
    for v in versions:
        try:
            pv = Version(v)
        except InvalidVersion:
            continue
        if not pv.is_prerelease and not pv.is_devrelease:
            good.append(pv)
    return str(min(good)) if good else None


SERVER_DEPS = {
    "postgres": ("psycopg2", "psycopg2-binary", "psycopg", "asyncpg", "pg8000", "psycopg-binary"),
    "mysql": ("pymysql", "mysqlclient", "aiomysql", "asyncmy", "mysql-connector-python"),
    "mongodb": ("pymongo", "motor", "mongoengine", "beanie"),
}


def database_server(profile: RepoProfile) -> str | None:
    """The database server a project is built for, from its default URL, drivers, settings and dependencies."""
    url = (profile.database.default_url or "").lower()
    for server, schemes in (("postgres", ("postgres",)), ("mysql", ("mysql", "mariadb")), ("mongodb", ("mongodb",))):
        if url.startswith(schemes):
            return server
    if url.startswith("sqlite"):
        return None
    drivers = set(profile.database.drivers)
    for server in ("postgres", "mysql", "mongodb"):
        if server in drivers:
            return server
    names = {e.name for e in profile.env_vars}
    if any(x.startswith(("POSTGRES_", "PG")) for x in names):
        return "postgres"
    if any(x.startswith("MYSQL_") for x in names):
        return "mysql"
    declared = {normalize(d) for d in profile.declared_deps}
    for server, deps in SERVER_DEPS.items():
        if declared & set(deps):
            return server
    return None


def infer_env_value(name: str, profile: RepoProfile, example: bool = False) -> tuple[str, bool]:
    """Returns (value, needs_real_value)."""
    n = name.upper()
    if re.search(r"(DATABASE|DB)_?(URL|URI)", n):
        # Never swap a PostgreSQL/MySQL project onto SQLite: that "verifies" a database the project does not use.
        server = database_server(profile)
        if server == "postgres":
            return "postgresql://postgres:postgres@localhost:5432/app", False
        if server == "mysql":
            return "mysql://root:root@localhost:3306/app", False
        if server == "mongodb":
            return "mongodb://localhost:27017/app", False
        return "sqlite:///./app.db", False
    if re.search(r"(DATABASE|DB)_?PATH", n):
        return "./app.db", False
    if "REDIS" in n:
        return "redis://localhost:6379/0", False
    if re.search(r"(OPENAI|ANTHROPIC|STRIPE|AWS|GITHUB|SENDGRID|TWILIO|GOOGLE|SLACK).*(KEY|TOKEN|SECRET)", n):
        return "replace-me", True
    if re.search(r"SECRET|PASSWORD|SALT|TOKEN|_KEY$", n):
        return ("change-me" if example else secrets.token_hex(24)), False
    if re.search(r"(SECONDS|_TTL|TIMEOUT|LIMIT|_SIZE|_COUNT|WORKERS|RETRIES|INTERVAL)$", n) or n.startswith("MAX_"):
        return "60", False
    if n.endswith("PORT"):
        return "8000", False
    if n.endswith("HOST"):
        return "127.0.0.1", False
    if n in ("DEBUG", "TESTING") or n.endswith("_DEBUG"):
        return "false", False
    if n in ("ENV", "ENVIRONMENT", "APP_ENV", "FLASK_ENV", "NODE_ENV", "STAGE"):
        return "development", False
    if "LOG_LEVEL" in n:
        return "INFO", False
    if n.endswith(("_URL", "_URI", "_ENDPOINT")):
        return "http://localhost:8000", True
    if n.endswith(("_DIR", "_PATH")):
        return "./data", False
    return "changeme", True


def author_env_values(ws: Path) -> dict[str, str]:
    """Values the repository's own CI sets for its variables (`-e DATABASE_URL=sqlite://sqlite.db`, `env:` maps).

    The author ran the project with these, so they beat a guessed value. Values pointing at a host other than
    this machine (a compose service such as `web-db`) or using CI expressions are skipped.
    """
    out: dict[str, str] = {}
    files = sorted((ws / ".github" / "workflows").glob("*.y*ml")) + [ws / ".gitlab-ci.yml"]
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"(?:^|[\s-])([A-Z][A-Z0-9_]{2,})(?:=|: )['\"]?([^\s'\"\\]+)", text, re.M):
            name, value = m.group(1), m.group(2)
            if "${" in value or "$(" in value or name in out:
                continue
            host = re.match(r"\w+://(?:[^@/]*@)?([^:/]*)", value)
            if host and not value.startswith("sqlite") and host.group(1) and host.group(1) not in ("localhost", "127.0.0.1", "0.0.0.0"):
                continue
            out[name] = value
    return out


class RuleEngine:
    def __init__(self, sandbox: Sandbox, profile: RepoProfile):
        self.sb = sandbox
        self.ws = sandbox.workspace
        self.profile = profile
        self.project = profile.python_root  # Python project folder: manifests, .env and migrations live here

    def plan(self, diagnoses: list[Diagnosis]) -> tuple[list[RepairAction], list[Diagnosis]]:
        actions, unhandled = [], []
        env_batch: list[Diagnosis] = []
        for d in diagnoses:
            if d.kind == FailureKind.MISSING_ENV_VAR:
                env_batch.append(d)
                continue
            fn = getattr(self, f"fix_{d.kind.value}", None)
            action = fn(d) if fn else None
            if action:
                action.diagnosis = d.key
                actions.append(action)
            else:
                unhandled.append(d)
        if env_batch:
            action = self.fix_env_vars(env_batch)
            if action:
                actions.append(action)
            else:
                unhandled.extend(env_batch)
        # de-duplicate identical actions (two diagnoses -> same fix)
        uniq: dict[str, RepairAction] = {}
        for a in actions:
            uniq.setdefault(a.fingerprint, a)
        return list(uniq.values()), unhandled

    # ------------------------------------------------------------ dependencies
    def fix_missing_module(self, d: Diagnosis) -> RepairAction | None:
        pkg = d.data.get("package") or package_for_import(d.subject or "")
        if not pkg:
            return None
        if _manifest_declaring(self.ws, pkg, self.project):
            return None  # declared but still missing: install failed -> other rules handle it
        if d.subject and declared_provider(d.subject, self.profile.declared_deps):
            return None  # faiss-cpu provides faiss: adding the `faiss` project would be wrong
        manifest = _primary_manifest(self.ws, self.project)
        mapped = "" if normalize(pkg) == normalize(d.subject or "") else f" (import name '{d.subject}' ships in the '{pkg}' distribution)"
        return RepairAction(
            kind="add_dependency", title=f"Declare missing dependency {pkg}",
            rationale=f"`{d.subject}` is imported by the code but no manifest declares it{mapped}.",
            file_edits=[{"op": "add_requirement", "path": manifest, "package": pkg}], confidence=0.9,
        )

    fix_undeclared_import = fix_missing_module

    def fix_no_matching_version(self, d: Diagnosis) -> RepairAction | None:
        pkg = d.subject
        if d.data.get("pin_predates_python"):
            # The pinned release exists, only not for this interpreter: run it where it does, changing no file.
            action = self._switch_to_older_python(f"{pkg}{d.data.get('spec') or ''} has no release for Python {{cur}}", d)
            if action:
                return action
        manifest = _manifest_declaring(self.ws, pkg, self.project)
        if not manifest:
            return None
        if d.data.get("pin_predates_python"):
            nearest = _nearest_stable(d.data.get("available", []))
            if nearest:
                return RepairAction(
                    kind="relax_pin", title=f"Repin {pkg}{d.data.get('spec') or ''} → {pkg}=={nearest}",
                    rationale=f"{d.message}. {nearest} is the closest release this Python can install, the smallest "
                              "change from the pin (no older interpreter is available to keep it as is).",
                    file_edits=[{"op": "set_requirement", "path": manifest, "package": pkg, "spec": f"=={nearest}"}],
                    confidence=0.7)
        latest = _latest_stable(d.data.get("available", []))
        spec = f"=={latest}" if latest else None
        why = f"the newest stable release is {latest}" if latest else "the index lists no usable releases for the pin"
        return RepairAction(
            kind="relax_pin", title=f"Repin {pkg}{d.data.get('spec') or ''} → {pkg}{spec or ' (unpinned)'}",
            rationale=f"No release of {pkg} matches '{d.data.get('spec')}'; {why}.",
            file_edits=[{"op": "set_requirement", "path": manifest, "package": pkg, "spec": spec}], confidence=0.8,
        )

    def fix_dependency_conflict(self, d: Diagnosis) -> RepairAction | None:
        pkg = d.subject
        manifest = _manifest_declaring(self.ws, pkg, self.project)
        if not manifest:
            return None
        required = (d.data.get("required") or "").strip()
        spec = required if required and re.match(r"^[=<>!~]", required) else None
        return RepairAction(
            kind="resolve_conflict", title=f"Relax {pkg} pin to satisfy dependents ({spec or 'unpinned'})",
            rationale=f"{d.message}. Using the constraint the dependent package declares keeps the resolver satisfiable.",
            file_edits=[{"op": "set_requirement", "path": manifest, "package": pkg, "spec": spec}], confidence=0.8,
        )

    def _older_python(self) -> tuple[str, str] | None:
        """(current, target): the newest interpreter older than the current one that the repo allows
        and the sandbox can switch to."""
        from packaging.specifiers import InvalidSpecifier, SpecifierSet

        cur = self.sb.interpreter_version()
        if not cur:
            return None
        major, minor = (int(x) for x in cur.split("."))
        try:
            allowed = SpecifierSet(self.profile.python_requires or "")
        except InvalidSpecifier:  # exact pins such as "3.10" from .python-version
            allowed = SpecifierSet()
        for m in range(minor - 1, 7, -1):
            target = f"{major}.{m}"
            if allowed.contains(f"{target}.0") and self.sb.can_switch_python(target):
                return cur, target
        return None

    def _switch_to_older_python(self, why: str, d: Diagnosis) -> RepairAction | None:
        older = self._older_python()
        if not older:
            return None
        cur, target = older
        return RepairAction(
            kind="switch_python", title=f"Run on Python {target}: {why.format(cur=cur)}",
            rationale=f"{d.message}. Python {target} is installed and allowed by the repository; its pinned "
                      "versions install there unchanged, so no file needs editing.",
            sandbox_changes={"python": target}, confidence=0.75)

    def fix_packaging_invalid(self, d: Diagnosis) -> RepairAction | None:
        pyproject = Path(self.project) / "pyproject.toml"
        text = (self.ws / pyproject).read_text(encoding="utf-8", errors="replace") if (self.ws / pyproject).exists() else ""
        if not text or "[tool.setuptools" in text:
            return None  # an existing setuptools section is the author's choice: do not second-guess it
        skip = {"migrations", "alembic", "tests", "test", "docs", "doc", "scripts", "examples", "tools", "benchmarks"}
        ship = [p for p in d.data.get("packages", []) if p not in skip]
        if not ship:
            return None
        include = ", ".join(f'"{p}*"' for p in ship)
        return RepairAction(
            kind="fix_packaging", title=f"Tell setuptools which package to build ({', '.join(ship)})",
            rationale=f"{d.message}. Listing the application package lets `pip install .` (and Docker builds that run "
                      f"it) succeed; {', '.join(sorted(set(d.data.get('packages', [])) - set(ship))) or 'nothing'} stays out.",
            file_edits=[{"op": "append", "path": pyproject.as_posix(),
                         "content": f"\n[tool.setuptools.packages.find]\ninclude = [{include}]\n"}],
            confidence=0.8)

    def fix_python_version(self, d: Diagnosis) -> RepairAction | None:
        top = d.subject or ""
        if d.data.get("reason") == "no_wheel":
            action = self._switch_to_older_python(f"{top} does not build on Python {{cur}}", d)
            if action:
                return action
            m = re.fullmatch(r"==\s*([\w.]+)", (d.data.get("spec") or "").strip())
            manifest = _manifest_declaring(self.ws, top, self.project)
            if m and manifest:
                return RepairAction(
                    kind="relax_pin", title=f"Allow {top} newer than {m.group(1)} (no wheel for this Python)",
                    rationale=f"{d.message}, and no older interpreter is available. A newer release ships wheels for "
                              "this Python.",
                    file_edits=[{"op": "set_requirement", "path": manifest, "package": top, "spec": f">={m.group(1)}"}],
                    confidence=0.6)
            return None
        if d.data.get("reason") == "package_too_old":
            # Prefer an older interpreter: it keeps the repository's pins exactly as released.
            older = self._older_python()
            if older:
                cur, target = older
                return RepairAction(
                    kind="switch_python", title=f"Run on Python {target}: installed {top} predates Python {cur}",
                    rationale=f"{d.message}. The repository allows Python {target}, where its pinned versions work.",
                    sandbox_changes={"python": target}, confidence=0.75)
            dist = package_for_import(top)
            manifest = _manifest_declaring(self.ws, dist, self.project)
            if manifest:
                return RepairAction(
                    kind="resolve_conflict", title=f"Unpin {dist} so a release that supports this Python installs",
                    rationale=f"{d.message}, and no older interpreter is available to the sandbox.",
                    file_edits=[{"op": "set_requirement", "path": manifest, "package": dist, "spec": None}],
                    confidence=0.6)
            return None
        if top in SHIMS:
            # Prefer the interpreter the repo asked for when the sandbox can switch to it.
            requested = self.profile.python_requires
            if self.sb.kind == "docker" and requested:
                return RepairAction(
                    kind="switch_python", title=f"Run on Python {requested} as the repo specifies",
                    rationale=f"{d.message}; the repository pins Python {requested}.",
                    sandbox_changes={"python": requested}, confidence=0.85)
            pkg = SHIMS[top]
            if _manifest_declaring(self.ws, pkg, self.project):
                return None
            return RepairAction(
                kind="add_dependency", title=f"Add {pkg} to provide the removed '{top}' module",
                rationale=f"{d.message}. `{pkg}` provides a compatible implementation on modern Python.",
                file_edits=[{"op": "add_requirement", "path": _primary_manifest(self.ws, self.project), "package": pkg}], confidence=0.75)
        if d.data.get("required") and self.sb.kind != "docker":
            from packaging.specifiers import InvalidSpecifier, SpecifierSet
            try:
                allowed = SpecifierSet(d.data["required"])
            except InvalidSpecifier:
                return None
            target = next((f"3.{m}" for m in range(20, 7, -1)
                           if allowed.contains(f"3.{m}.0") and self.sb.can_switch_python(f"3.{m}")), None)
            if target:
                return RepairAction(
                    kind="switch_python", title=f"Run on Python {target} as the project requires ({d.data['required']})",
                    rationale=f"The project declares requires-python {d.data['required']}; Python {target} is installed.",
                    sandbox_changes={"python": target}, confidence=0.85)
            return None
        if d.data.get("required") and self.sb.kind == "docker":
            return RepairAction(
                kind="switch_python", title=f"Switch interpreter to satisfy Python {d.data['required']}",
                rationale=d.message, sandbox_changes={"python": d.data["required"]}, confidence=0.7)
        return None

    def fix_node_missing_module(self, d: Diagnosis) -> RepairAction | None:
        name = d.subject
        if not name or not re.fullmatch(r"[@\w./-]+", name):
            return None
        return RepairAction(
            kind="add_node_dependency", title=f"Install and declare npm package {name}",
            rationale=f"'{name}' is required by the source but not declared in package.json.",
            commands=[f"npm install {name} --save --no-audit --no-fund"], confidence=0.85)

    # ------------------------------------------------------------ environment
    def fix_env_vars(self, diags: list[Diagnosis]) -> RepairAction | None:
        proj = Path(self.project)
        current = load_dotenv(self.ws / proj / ".env")
        example_path = self.ws / proj / ".env.example"
        example = load_dotenv(example_path)
        names = [d.subject for d in diags if d.subject]
        # Fix every required-without-default variable at once instead of one per iteration.
        names += [e.name for e in self.profile.env_vars if e.required and e.name not in names and e.language == "python"]
        missing = [n for n in dict.fromkeys(names) if n not in current]
        if not missing:
            return None
        env_lines, example_lines, placeholders = [], [], []
        author = author_env_values(self.ws)
        from_ci = [n for n in missing if n in author and n not in example]
        for n in missing:
            val, needs_real = (author[n], False) if n in author else infer_env_value(n, self.profile)
            ex_val = example.get(n) or author.get(n) or infer_env_value(n, self.profile, example=True)[0]
            env_lines.append(f"{n}={example.get(n) or val}")
            if n not in example:
                example_lines.append(f"{n}={ex_val}")
            if needs_real and not example.get(n):
                placeholders.append(n)
        edits = []
        if example_lines:
            header = "" if example_path.exists() else "# Generated by RepoDoctor: required configuration\n"
            edits.append({"op": "append", "path": (proj / ".env.example").as_posix(), "content": header + "\n".join(example_lines) + "\n"})
        edits.append({"op": "append", "path": (proj / ".env").as_posix(), "content": "\n".join(env_lines) + "\n"})
        note = f" Placeholders need real values: {', '.join(placeholders)}." if placeholders else ""
        if from_ci:
            note += f" Values for {', '.join(from_ci)} are the ones the repository's own CI uses."
        return RepairAction(
            kind="configure_env", title=f"Provide {len(missing)} required environment variable(s)",
            rationale=f"The code reads {', '.join(missing)} without a default and fails when unset. "
                      f"Documented them in .env.example and created a local .env with safe development values.{note}",
            file_edits=edits, setup_commands=[self.sb.in_project("cp .env.example .env") + "  # then fill in real secrets"],
            confidence=0.85, sandbox_changes={})

    # --------------------------------------------------------------- database
    def fix_db_schema_missing(self, d: Diagnosis) -> RepairAction | None:
        db = self.profile.database
        if db.migration_tool == "alembic":
            cmd = runbook = self.sb.in_project("alembic upgrade head")
        elif db.migration_tool == "script" and db.migration_files:
            script = db.migration_files[0]
            if self.project:
                script = Path(script).relative_to(self.project).as_posix() if script.startswith(f"{self.project}/") else f"../{script}"
            cmd = runbook = self.sb.in_project(f"python {script}")
        elif db.migration_tool == "sql" and db.migration_files:
            (self.ws / ".repodoctor").mkdir(exist_ok=True)
            (self.ws / ".repodoctor" / "apply_sql.py").write_text(APPLY_SQL, encoding="utf-8")
            files = " ".join(self.sb.quote(f) for f in db.migration_files)
            default = db.default_url or "sqlite:///./app.db"
            cmd = f"python .repodoctor/apply_sql.py {db.url_env or 'DATABASE_URL'} {default} {files}"
            var = db.url_env or "DATABASE_URL"
            runbook = f"for f in {files}; do sqlite3 \"$(echo ${{{var}:-{default}}} | sed 's|sqlite:///||')\" < $f; done"
        else:
            return None
        return RepairAction(
            kind="run_migrations", title=f"Apply database migrations ({db.migration_tool})",
            rationale=f"{d.message}. The repository ships migrations that were never applied.",
            commands=[cmd], setup_commands=[runbook], confidence=0.85)

    def fix_db_unreachable(self, d: Diagnosis) -> RepairAction | None:
        # Not a repository defect: the database server is missing from this machine. Substituting SQLite would
        # prove a database the project does not use, so this is reported as an environment limit instead.
        return None

    # ------------------------------------------------------------ deploy/config
    def fix_config_mismatch(self, d: Diagnosis) -> RepairAction | None:
        p = d.data
        if p.get("issue") != "port_mismatch":
            return None
        old, new = f":{p['found_port']}", f":{p['expected_port']}"
        return RepairAction(
            kind="align_config", title=f"Point frontend at backend port {p['expected_port']}",
            rationale=p["message"] + ". Requests from the UI would fail with connection refused.",
            file_edits=[{"op": "replace_in_line", "path": p["file"], "line": p["line"], "old": old, "new": new}],
            confidence=0.85)

    def fix_dockerfile_invalid(self, d: Diagnosis) -> RepairAction | None:
        p = d.data
        issue, ref, rel = p.get("issue"), p.get("ref", ""), p.get("file")
        if issue == "copy_missing":
            base = Path(ref).name
            matches = [m for m in self.ws.rglob(base) if ".repodoctor" not in m.parts and ".git" not in m.parts]
            if not matches and base.startswith("requirements"):
                matches = requirements_files(self.ws)
            if len(matches) != 1:
                return None
            new = matches[0].relative_to(self.ws).as_posix()
            dest = p.get("dest", ".")
            # Keep the in-image filename stable so later RUN steps that reference it still work.
            keep = Path(ref).name if dest in (".", "./") else dest
            return RepairAction(
                kind="fix_dockerfile", title=f"Fix COPY source '{ref}' → '{new}'",
                rationale=f"{p['message']}; the file lives at {new}, so `docker build` would fail.",
                file_edits=[{"op": "replace_in_line", "path": rel, "line": p["line"],
                             "old": f"{ref} {dest}", "new": f"{new} {keep}"}], confidence=0.8)
        if issue == "cmd_missing":
            entry = next((e for e in self.profile.entrypoints if e["file"].endswith(".py")), None)
            if not entry:
                return None
            return RepairAction(
                kind="fix_dockerfile", title=f"Fix container command '{ref}' → '{entry['file']}'",
                rationale=f"{p['message']}; the detected entrypoint is {entry['file']}.",
                file_edits=[{"op": "replace_in_line", "path": rel, "line": p["line"], "old": ref, "new": entry["file"]}], confidence=0.75)
        return None


APPLY_SQL = r'''
import os, re, sqlite3, sys
url = os.environ.get(sys.argv[1]) or sys.argv[2]
path = re.sub(r"^sqlite(\+\w+)?:///", "", url)
con = sqlite3.connect(path)
for f in sys.argv[3:]:
    con.executescript(open(f, encoding="utf-8").read())
    print(f"applied {f}")
con.commit()
'''

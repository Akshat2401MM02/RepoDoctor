"""Repository intelligence.

Builds a `RepoProfile` purely from static analysis: no code from the target
repository is executed here. Uses the Python AST (not regexes) for imports,
environment variables, entrypoints and test discovery, and builds an internal
module dependency graph that the dashboard renders.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

from ..models import DatabaseInfo, EnvVar, GraphEdge, GraphNode, RepoProfile
from .import_map import HARNESS_PROVIDED, REMOVED_STDLIB, declared_provider, import_key, package_for_import
from .manifests import (
    find_python_root,
    parse_package_json,
    parse_pyproject,
    parse_requirements,
    parse_setup_py,
    requested_extras,
    requirements_files,
)

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".repodoctor", "dist",
    "build", ".tox", ".mypy_cache", ".pytest_cache", "site-packages", ".idea", ".vscode",
}
STDLIB = set(sys.stdlib_module_names) | {"__future__"}
TOOLING_FILES = {"noxfile.py", "fabfile.py", "setup.py"}  # build scripts get their imports from build-system.requires
DB_DRIVERS = {
    "sqlite3": "sqlite", "sqlalchemy": "sqlalchemy", "sqlmodel": "sqlalchemy", "psycopg2": "postgres",
    "psycopg": "postgres", "asyncpg": "postgres", "pymysql": "mysql", "MySQLdb": "mysql",
    "pymongo": "mongodb", "motor": "mongodb", "peewee": "peewee", "databases": "databases",
    "redis": "redis",
}
APP_FACTORIES = ("create_app", "make_app", "get_app", "get_application", "create_application", "build_app", "init_app")
SERVER_HINTS = ("flask", "fastapi", "uvicorn", "django", "aiohttp", "http.server", "socketserver", "tornado", "starlette")
NODE_BUILTINS = {
    "assert", "buffer", "child_process", "cluster", "crypto", "dgram", "dns", "events", "fs", "http",
    "http2", "https", "net", "os", "path", "perf_hooks", "process", "querystring", "readline",
    "stream", "string_decoder", "timers", "tls", "tty", "url", "util", "v8", "vm", "worker_threads",
    "zlib", "module", "test", "async_hooks", "inspector",
}
URL_RE = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::(\d{2,5}))?[^\s'\"`]*")
CREATE_TABLE_RE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)", re.I)
# Where a deployment says the server listens: `uvicorn main:app --port 8000`, `gunicorn -b 0.0.0.0:8000`.
DECLARED_PORT_RE = re.compile(r"(?:--port[= ]|--bind[= ]\S*:|-b \S*:)(\d{2,5})\b")


def iter_files(root: Path, skip: set[str] = SKIP_DIRS) -> list[tuple[Path, Path]]:
    """Every file under `root` as (path, relative path), sorted.

    Skipped folders are never entered: the ladder rescans on every climb, by which time `npm install` may have
    put tens of thousands of files in node_modules.
    """
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip]
        found += [p for n in names if n not in skip and (p := Path(folder, n)).is_file()]
    return [(p, p.relative_to(root)) for p in sorted(found)]


def _is_test_file(rel: Path) -> bool:
    name = rel.name
    return (
        "tests" in rel.parts or "test" in rel.parts
        or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    )


def _module_name(rel: Path, source_roots: list[Path]) -> str:
    for src in source_roots:
        try:
            sub = rel.relative_to(src)
            break
        except ValueError:
            continue
    else:
        sub = rel
    parts = list(sub.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


class _PyVisitor(ast.NodeVisitor):
    """Collects imports, env-var reads, side effects and app objects from one module."""

    def __init__(self) -> None:
        self.imports: list[tuple[str, int]] = []      # (module, relative level)
        self.env: dict[str, dict] = {}
        self.app_objects: list[tuple[str, str]] = []   # (var, framework)
        self.has_main_guard = False
        self.unguarded_calls = False
        self.tablenames: list[str] = []
        self.test_count = 0
        self.ports: list[int] = []

    # -- imports -------------------------------------------------------------
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append((alias.name, 0))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod = node.module or ""
        if node.level and not mod:
            for alias in node.names:
                self.imports.append((alias.name, node.level))
        else:
            self.imports.append((mod, node.level))
            # `from pkg import sub` may import a submodule; the graph resolves the longest match.
            for alias in node.names:
                if alias.name != "*":
                    self.imports.append((f"{mod}.{alias.name}", node.level))

    def visit_If(self, node: ast.If) -> None:
        # `if TYPE_CHECKING:` bodies never run: their imports are for type checkers, not runtime deps.
        t = node.test
        if (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (
                isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING"):
            for child in node.orelse:
                self.visit(child)
            return
        self.generic_visit(node)

    # -- environment variables ------------------------------------------------
    @staticmethod
    def _is_environ(node: ast.AST) -> bool:
        return (
            (isinstance(node, ast.Attribute) and node.attr == "environ")
            or (isinstance(node, ast.Name) and node.id == "environ")
        )

    def _record_env(self, name: str, default: ast.AST | None, has_default: bool) -> None:
        value = None
        if isinstance(default, ast.Constant) and default.value is not None:
            value = str(default.value)
        entry = self.env.setdefault(name, {"has_default": has_default, "default": value})
        # A variable read without a default anywhere is required.
        entry["has_default"] = entry["has_default"] and has_default
        if value is not None and entry.get("default") is None:
            entry["default"] = value

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if self._is_environ(node.value) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            if isinstance(node.ctx, ast.Load):
                self._record_env(node.slice.value, None, False)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = None
        if isinstance(func, ast.Attribute):
            if func.attr in ("get", "setdefault") and self._is_environ(func.value):
                name = "get"
            elif func.attr == "getenv":
                name = "getenv"
        elif isinstance(func, ast.Name) and func.id == "getenv":
            name = "getenv"
        if name and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            default = node.args[1] if len(node.args) > 1 else next(
                (k.value for k in node.keywords if k.arg in ("default", "value")), None)
            has_default = default is not None and not (isinstance(default, ast.Constant) and default.value is None)
            self._record_env(node.args[0].value, default, has_default)
        for kw in node.keywords:
            if kw.arg == "port" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                self.ports.append(kw.value.value)
        self.generic_visit(node)

    # -- misc ------------------------------------------------------------------
    def visit_Assign(self, node: ast.Assign) -> None:
        # Only a module-level name is something `uvicorn mod:var` can load: `application = FastAPI()` inside
        # get_application() is a local (fastapi-realworld).
        if isinstance(node.value, ast.Call) and not getattr(self, "_fn_depth", 0):
            fn = node.value.func
            fname = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if fname in ("FastAPI", "Flask", "Starlette", "Quart", "Sanic"):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        self.app_objects.append((t.id, fname.lower()))
            elif fname in APP_FACTORIES:
                # `app = create_app()` in wsgi.py: the application factory pattern (Flask docs, FastAPI templates).
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        self.app_objects.append((t.id, "factory"))
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == "__tablename__" and isinstance(node.value, ast.Constant):
                self.tablenames.append(str(node.value.value))
            if isinstance(t, ast.Name) and t.id.upper() == "PORT" and isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
                self.ports.append(node.value.value)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        # pydantic-settings: every field of a BaseSettings class is read from the environment (case-insensitive,
        # with the class's env_prefix). FastAPI projects declare DATABASE_URL this way far more than with os.getenv.
        bases = {b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", "") for b in node.bases}
        if any(b.endswith("BaseSettings") for b in bases):
            prefix = ""
            for stmt in node.body:
                cfg = None
                if isinstance(stmt, ast.Assign) and any(getattr(t, "id", "") == "model_config" for t in stmt.targets):
                    cfg = stmt.value
                if isinstance(cfg, ast.Call):
                    for kw in cfg.keywords:
                        if kw.arg == "env_prefix" and isinstance(kw.value, ast.Constant):
                            prefix = str(kw.value.value)
                elif isinstance(cfg, ast.Dict):
                    for k, v in zip(cfg.keys, cfg.values, strict=False):
                        if isinstance(k, ast.Constant) and k.value == "env_prefix" and isinstance(v, ast.Constant):
                            prefix = str(v.value)
                if isinstance(stmt, ast.ClassDef) and stmt.name == "Config":
                    for inner in stmt.body:
                        if isinstance(inner, ast.Assign) and any(getattr(t, "id", "") == "env_prefix" for t in inner.targets) \
                                and isinstance(inner.value, ast.Constant):
                            prefix = str(inner.value.value)
            for stmt in node.body:
                if not (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)):
                    continue
                name = stmt.target.id
                if name.startswith("_") or name == "model_config":
                    continue
                value = stmt.value
                if isinstance(value, ast.Call) and getattr(value.func, "id", getattr(value.func, "attr", "")) == "Field":
                    value = value.args[0] if value.args else next(
                        (k.value for k in value.keywords if k.arg in ("default", "default_factory")), None)
                    if isinstance(value, ast.Constant) and value.value is Ellipsis:
                        value = None
                self._record_env(f"{prefix}{name}".upper(), value, value is not None)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.name.startswith("test"):
            self.test_count += 1
        self._fn_depth = getattr(self, "_fn_depth", 0) + 1
        try:
            self.generic_visit(node)
        finally:
            self._fn_depth -= 1

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]


def _analyse_module(tree: ast.Module) -> _PyVisitor:
    v = _PyVisitor()
    v.visit(tree)
    for stmt in tree.body:
        if isinstance(stmt, ast.If):
            test = stmt.test
            if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"):
                v.has_main_guard = True
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            v.unguarded_calls = True
    return v


def _is_test_script(rel: Path, v: _PyVisitor) -> bool:
    """A file named like a pytest test that is really a script run on its own (`python test_x.py`).

    Pytest would import it to collect it, running its top-level code (requests to live services, servers
    waited on), so the tests rung must not hand it to pytest. Files that import pytest are always tests.
    """
    name = rel.name
    if not (name.startswith("test_") or name.endswith("_test.py")) or not name.endswith(".py"):
        return False
    if any(i.split(".")[0] == "pytest" for i, _ in v.imports):
        return False
    return v.has_main_guard or v.test_count == 0


def _python_requires(root: Path, pyproject_req: str | None) -> str | None:
    pv = root / ".python-version"
    if pv.exists():
        return pv.read_text(encoding="utf-8", errors="replace").strip().splitlines()[0]
    rt = root / "runtime.txt"
    if rt.exists():
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", rt.read_text(encoding="utf-8", errors="replace"))
        if m:
            return m.group(1)
    return pyproject_req


def scan_repository(root: Path) -> RepoProfile:
    root = root.resolve()
    profile = RepoProfile(name=root.name)
    python_root = find_python_root(root)
    profile.python_root = python_root
    pr, prel = root / python_root, Path(python_root)

    def in_project(rel: Path) -> Path | None:
        """`rel` relative to the Python project folder, or None if it lies outside it."""
        try:
            return rel.relative_to(prel)
        except ValueError:
            return None

    files = iter_files(root)
    profile.file_count = len(files)

    # ---------------------------------------------------------------- manifests
    declared: dict[str, str] = {}
    pyproject_req = None
    for req in requirements_files(pr):
        profile.manifests.append(req.relative_to(root).as_posix())
        declared.update(parse_requirements(req))
    if (pr / "pyproject.toml").exists():
        profile.manifests.append((prel / "pyproject.toml").as_posix())
        deps, pyproject_req, _ = parse_pyproject(pr / "pyproject.toml")
        declared.update(deps)
    if (pr / "setup.py").exists():
        profile.manifests.append((prel / "setup.py").as_posix())
        declared.update(parse_setup_py(pr / "setup.py"))
    if (pr / "Pipfile").exists():
        profile.manifests.append((prel / "Pipfile").as_posix())

    pkg_json = parse_package_json(root / "package.json") if (root / "package.json").exists() else {}
    if pkg_json:
        profile.manifests.append("package.json")
        profile.ecosystems.append("node")

    py_files = [(p, r) for p, r in files if p.suffix == ".py"]
    if py_files or any(m for m in profile.manifests if m != "package.json"):
        profile.ecosystems.insert(0, "python")
    profile.python_requires = _python_requires(pr, None) or _python_requires(root, pyproject_req)

    # ---------------------------------------------------------- python modules
    # src/ is a source root (src layout) unless it is itself a package: `from src.utils import x` with src/__init__.py.
    src_layout = (pr / "src").is_dir() and not (pr / "src" / "__init__.py").exists()
    source_roots = [prel / "src"] if src_layout else ([prel] if python_root else [])
    local_top: set[str] = set()
    for p, rel in py_files:
        mod = _module_name(rel, source_roots)
        if mod:
            local_top.add(mod.split(".")[0])
        # Scripts often reach sibling folders through sys.path (tools/, tests_data/): a module that exists
        # anywhere in the repository is this project's code, never a package to fetch from PyPI.
        local_top.add(p.parent.name if p.name == "__init__.py" else p.stem)
        if _is_test_file(rel):
            # pytest (rootdir "prepend" import mode) puts a test file's first ancestor directory without
            # an __init__.py on sys.path, so its siblings import as top-level names: tests/test_pkg/...
            # is imported as `test_pkg`. Those are local code, not packages to fetch from PyPI.
            base = p.parent
            while base != root and (base / "__init__.py").exists():
                base = base.parent
            local_top.add(p.relative_to(base).parts[0].removesuffix(".py"))

    module_info: dict[str, tuple[Path, _PyVisitor]] = {}
    env: dict[str, dict] = {}
    env_files: dict[str, set[str]] = {}
    third_party: dict[str, set[str]] = {}
    db_drivers: set[str] = set()
    tablenames: list[str] = []
    loc = 0

    main_scripts: set[str] = set()
    for p, rel in py_files:
        text = p.read_text(encoding="utf-8", errors="replace")
        loc += text.count("\n")
        try:
            tree = ast.parse(text, filename=rel.as_posix())
        except SyntaxError as exc:
            profile.warnings.append(f"SyntaxError in {rel}:{exc.lineno}: {exc.msg} (may need a different Python version)")
            continue
        v = _analyse_module(tree)
        mod = _module_name(rel, source_roots)
        module_info[mod] = (rel, v)
        is_test = _is_test_file(rel) and in_project(rel) is not None  # pytest runs from the project folder
        if is_test and _is_test_script(rel, v):
            profile.test_scripts.append(rel.as_posix())
            if v.has_main_guard:
                main_scripts.add(rel.as_posix())
        elif is_test:
            profile.test_files.append(rel.as_posix())
            profile.static_test_count += v.test_count
        for name, meta in v.env.items():
            cur = env.setdefault(name, {"has_default": True, "default": None})
            cur["has_default"] = cur["has_default"] and meta["has_default"]
            cur["default"] = cur["default"] or meta["default"]
            env_files.setdefault(name, set()).add(rel.as_posix())
        tablenames.extend(v.tablenames)
        # Docs builds, task runners and setup.py are tooling: their imports (sphinx themes, nox, setuptools) are not needed to
        # run the project, so neither probe them nor declare them as runtime dependencies.
        tooling_file = (rel.parts[0] in ("docs", "doc") and len(rel.parts) > 1) or rel.name in TOOLING_FILES
        for imp, level in v.imports:
            if level or not imp or tooling_file:
                continue
            top = imp.split(".")[0]
            if top in DB_DRIVERS:
                db_drivers.add(top)
            if top in STDLIB or top in local_top:
                continue
            if top in HARNESS_PROVIDED and top != "setuptools":
                continue
            third_party.setdefault(import_key(imp), set()).add(rel.as_posix())
        # Removed-stdlib imports (e.g. distutils on 3.12+) need a shim package.
        for imp, level in v.imports:
            top = imp.split(".")[0] if imp else ""
            if not level and top in REMOVED_STDLIB and sys.version_info >= tuple(int(x) for x in REMOVED_STDLIB[top].split(".")):
                third_party.setdefault(top, set()).add(rel.as_posix())

    # `from google import genai` records both `google` and `google.genai`: keep only the specific one.
    for key in [k for k in third_party if "." in k]:
        parent = key.rsplit(".", 1)[0]
        while parent:
            third_party.pop(parent, None)
            parent = parent.rsplit(".", 1)[0] if "." in parent else ""
    # Standalone test scripts (own __main__) are never run (see test_scripts): what only they import is not needed.
    for key in [k for k, used_in in third_party.items() if used_in <= main_scripts]:
        del third_party[key]

    profile.loc = loc
    profile.local_modules = sorted(module_info)
    profile.used_imports = sorted(third_party)

    profile.declared_deps = declared
    extras = requested_extras([root / m for m in profile.manifests])
    for imp in sorted(third_party):
        if not declared_provider(imp, declared, extras):
            profile.undeclared_imports[imp] = package_for_import(imp)

    # Modules safe to import in the IMPORT probe (no top-level side effects).
    skip_names = {"setup", "conftest", "manage", "noxfile", "fabfile"}
    for mod, (rel, v) in sorted(module_info.items()):
        sub = in_project(rel)
        if not mod or sub is None or _is_test_file(rel) or rel.name.removesuffix(".py") in skip_names:
            continue  # only code inside the project folder is importable from where it runs
        if sub.parts and sub.parts[0] in ("scripts", "migrations", "alembic", "docs", "examples", "tools"):
            continue
        if v.unguarded_calls and not v.app_objects:
            continue
        profile.importable_modules.append(mod)

    if profile.test_files:
        profile.test_framework = "pytest"
    if profile.test_scripts:
        profile.warnings.append(f"{len(profile.test_scripts)} test_*.py file(s) are standalone scripts, not pytest tests; "
                                "they are not run by the tests rung")

    # ---------------------------------------------------------- env variables
    documented: set[str] = set()
    for example in [d / name for d in dict.fromkeys((root, pr))
                    for name in (".env.example", ".env.sample", ".env.template", "example.env")]:
        ep = example
        if ep.exists():
            for line in ep.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
                if m:
                    documented.add(m.group(1))
    js_env = re.compile(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)(\s*(?:\|\||\?\?))?")
    for p, rel in files:
        if p.suffix in (".js", ".mjs", ".cjs", ".ts") and "node_modules" not in rel.parts:
            for m in js_env.finditer(p.read_text(encoding="utf-8", errors="replace")):
                cur = env.setdefault(m.group(1), {"has_default": True, "default": None, "language": "node"})
                cur["has_default"] = cur["has_default"] and bool(m.group(2))
                env_files.setdefault(m.group(1), set()).add(rel.as_posix())
    for name, meta in sorted(env.items()):
        profile.env_vars.append(EnvVar(
            name=name, files=sorted(env_files.get(name, [])), has_default=meta["has_default"],
            default=meta.get("default"), required=not meta["has_default"], documented=name in documented,
            language=meta.get("language", "python"),
        ))

    # --------------------------------------------------------------- database
    db = DatabaseInfo()
    # VECTOR_DB_PATH / CHROMA_DB_PATH name a vector-store folder (PDF-GPT), not a database server to connect to.
    url_var = next((e for e in profile.env_vars if re.search(r"(DATABASE|DB)_?(URL|URI|PATH)", e.name)
                    and not re.search(r"VECTOR|FAISS|CHROMA|QDRANT|PINECONE|MILVUS|WEAVIATE|LANCE|EMBED|INDEX", e.name)),
                   None)
    if db_drivers - {"redis"} or url_var:
        db.detected = True
        db.drivers = sorted(DB_DRIVERS[d] for d in db_drivers if d != "redis")
        if url_var:
            db.url_env = url_var.name
            db.default_url = url_var.default
        if (pr / "alembic.ini").exists() or (root / "alembic.ini").exists():
            db.migration_tool = "alembic"
        sql_files = [rel for p, rel in files if p.suffix == ".sql" and (
            "migrations" in rel.parts or "schema" in rel.name or "migrate" in rel.as_posix() or "db" in rel.parts)]
        if sql_files and not db.migration_tool:
            db.migration_tool = "sql"
            db.migration_files = sorted(r.as_posix() for r in sql_files)
        init_scripts = [rel for p, rel in py_files if re.search(r"(init_db|create_db|migrate|create_tables|setup_db)", rel.name)]
        if init_scripts and not db.migration_tool:
            db.migration_tool = "script"
            db.migration_files = [r.as_posix() for r in init_scripts]
        tables = set(tablenames)
        for p, rel in files:
            if p.suffix == ".sql":
                tables.update(CREATE_TABLE_RE.findall(p.read_text(encoding="utf-8", errors="replace")))
        db.expected_tables = sorted(tables)
    profile.database = db

    # ------------------------------------------------------------- entrypoints
    candidates = ["main.py", "app.py", "server.py", "run.py", "wsgi.py", "asgi.py", "api.py"]
    seen_entry: set[str] = set()
    declared_port = None  # where the deployment config says the app listens
    for p, rel in files:
        n = rel.name.lower()
        if in_project(rel) is not None and (n.startswith("dockerfile") or n == "procfile"):
            if m := DECLARED_PORT_RE.search(p.read_text(encoding="utf-8", errors="replace")):
                declared_port = int(m.group(1))
                break
    def entry_rank(kv):
        rel, v = kv[1]
        special = rel.name == "manage.py" or any(i.split(".")[0] == "streamlit" for i, _ in v.imports)
        return (not special and rel.name not in candidates, rel.name not in candidates, len(rel.parts))
    for mod, (rel, v) in sorted(module_info.items(), key=entry_rank):
        sub = in_project(rel)
        if sub is None or _is_test_file(rel) or sub.parts[0] in ("scripts", "migrations", "tests"):
            continue
        imports = {i for i, _ in v.imports}
        is_server = any(i.split(".")[0] in SERVER_HINTS or i in SERVER_HINTS for i in imports)
        port = (v.ports or [None])[0]
        port_env = env.get("PORT", {}).get("default") if "PORT" in env and rel.as_posix() in env_files.get("PORT", ()) else None
        if port_env and str(port_env).isdigit():
            port = int(port_env)
        global_port = str(env.get("PORT", {}).get("default") or "")
        if port is None and is_server and global_port.isdigit():
            port = int(global_port)  # PORT read in a settings module elsewhere
        if "streamlit" in {i.split(".")[0] for i in imports} and len(sub.parts) <= 2:
            # A Streamlit app is a script run by `streamlit run`; importing it or `python app.py` does not serve it.
            entry = {"file": rel.as_posix(), "kind": "server", "port": 8765, "probe_port": True, "needs": "streamlit",
                     "command": f"python -m streamlit run {sub.as_posix()} --server.headless true --server.port 8765 "
                                "--browser.gatherUsageStats false"}
        elif rel.name == "manage.py" and "django" in {i.split(".")[0] for i in imports} and len(sub.parts) <= 2:
            entry = {"file": rel.as_posix(), "kind": "server", "port": 8765, "probe_port": True,
                     "command": f"python {sub.as_posix()} runserver 127.0.0.1:8765 --noreload"}
        elif v.has_main_guard and (rel.name in candidates or is_server) and len(sub.parts) <= 2 and not (
                v.app_objects and v.app_objects[0][1] != "factory" and rel.name in candidates):
            # A script inside a package (project/app.py doing `from project import models`) only runs as a module.
            in_package = len(sub.parts) > 1 and (pr / sub.parent / "__init__.py").exists()
            run = f"python -m {'.'.join(sub.with_suffix('').parts)}" if in_package else f"python {sub.as_posix()}"
            entry = {"file": rel.as_posix(), "command": run, "kind": "server" if is_server else "script", "port": port}
        elif v.app_objects and rel.name in candidates:
            var, fw = v.app_objects[0]
            if fw == "factory":
                used = {i.split(".")[0] for i in profile.used_imports}
                fw = "fastapi" if used & {"fastapi", "starlette"} else "flask" if used & {"flask", "quart"} else ""
                if not fw:
                    continue
            # 8765 is the port RepoDoctor itself starts the app on to probe it, not the app's own port.
            if fw in ("fastapi", "starlette"):
                entry = {"file": rel.as_posix(), "command": f"python -m uvicorn {mod}:{var} --host 127.0.0.1 --port 8765",
                         "kind": "server", "port": 8765, "needs": "uvicorn", "probe_port": True}
            else:
                entry = {"file": rel.as_posix(), "command": f"python -m flask --app {mod}:{var} run --port 8765",
                         "kind": "server", "port": 8765, "probe_port": True}
        else:
            continue
        if entry["file"] not in seen_entry:
            seen_entry.add(entry["file"])
            profile.entrypoints.append(entry)
            app_port = declared_port if entry.get("probe_port") else entry.get("port")
            if app_port:
                profile.service_ports.setdefault("backend", app_port)
    if not any(e["kind"] == "server" for e in profile.entrypoints):
        # The author's own start command: `gunicorn microblog:app` in a Procfile or boot script, FLASK_APP in .flaskenv.
        target = None
        for p, rel in files:
            if in_project(rel) is None or not (rel.name.lower() in ("procfile", ".flaskenv", ".env.example")
                                               or rel.name.lower().startswith("dockerfile") or rel.suffix == ".sh"):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"\b(gunicorn|uvicorn|hypercorn|waitress-serve)\b[^\n]*?\s([A-Za-z_][\w.]*):([A-Za-z_]\w*)\b", text)
            if m:
                target = (m.group(2), m.group(3), m.group(1), rel)
                break
            m = re.search(r"^\s*FLASK_APP\s*=\s*['\"]?([\w./]+?)(?:\.py)?(?::(\w+))?['\"]?\s*$", text, re.M)
            if m:
                target = (m.group(1).replace("/", "."), m.group(2) or "app", "flask", rel)
                break
        if target:
            mod, var, server, rel = target
            src = pr / Path(*mod.split("."))
            if src.with_suffix(".py").exists() or (src / "__init__.py").exists():
                used = {i.split(".")[0] for i in profile.used_imports}
                asgi = server in ("uvicorn", "hypercorn") or bool(used & {"fastapi", "starlette"})
                cmd = (f"python -m uvicorn {mod}:{var} --host 127.0.0.1 --port 8765" if asgi
                       else f"python -m flask --app {mod}:{var} run --port 8765")
                profile.entrypoints.append({"file": rel.as_posix(), "command": cmd, "kind": "server", "port": 8765,
                                            "probe_port": True, "declared_by": rel.as_posix()})
    if pkg_json:
        scripts = pkg_json.get("scripts") or {}
        if "start" in scripts:
            profile.entrypoints.append({"file": "package.json", "command": "npm start --silent", "kind": "node", "port": None})
        elif pkg_json.get("main") and (root / pkg_json["main"]).exists():
            profile.entrypoints.append({"file": pkg_json["main"], "command": f"node {pkg_json['main']}", "kind": "node", "port": None})
        test_script = scripts.get("test", "")
        if test_script and "no test specified" not in test_script:
            profile.test_framework = profile.test_framework or "npm"

    # Node imports / undeclared node deps
    if pkg_json:
        node_declared = set(pkg_json.get("dependencies") or {}) | set(pkg_json.get("devDependencies") or {})
        # Workspaces (npm/yarn/pnpm/bun) declare dependencies in each member's own package.json.
        configs = [p for p, _ in iter_files(root, skip={"node_modules", ".git"}) if p.suffix == ".json"]
        for member in configs:
            if member.name != "package.json" or member == root / "package.json":
                continue
            try:
                data = json.loads(member.read_text(encoding="utf-8", errors="replace"))
            except ValueError:
                continue
            for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                node_declared |= set(data.get(key) or {})
        # Path aliases (tsconfig/jsconfig "paths", the "@/" and "~/" conventions) name local files, not npm packages.
        aliases = {"@/", "~/", "#"}
        for cfg in configs:
            if not cfg.name.startswith(("tsconfig", "jsconfig")):
                continue
            for key in re.findall(r'"([^"]+?)\*?"\s*:\s*\[', cfg.read_text(encoding="utf-8", errors="replace")):
                if key not in ("lib", "types", "include", "exclude", "files", "references", "rootDirs", "typeRoots"):
                    aliases.add(key.rstrip("*"))
        req_re = re.compile(r"""(?:require\(\s*|from\s+|import\s+)['"]([^'"./][^'"]*)['"]""")
        for p, rel in files:
            if p.suffix in (".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx"):
                for m in req_re.finditer(p.read_text(encoding="utf-8", errors="replace")):
                    spec = m.group(1).removeprefix("node:")
                    if any(spec.startswith(a) for a in aliases if a):
                        continue
                    name = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
                    if name in NODE_BUILTINS:
                        continue
                    if name not in node_declared:
                        profile.undeclared_imports[f"node:{name}"] = name
                    if f"node:{name}" not in profile.used_imports:
                        profile.used_imports.append(f"node:{name}")

    # ------------------------------------------------------------ deploy files
    for p, rel in files:
        n = rel.name.lower()
        if n.startswith("dockerfile") or n in ("docker-compose.yml", "docker-compose.yaml", "compose.yaml",
                                               "compose.yml", "procfile", "fly.toml", "render.yaml", "app.json"):
            profile.deploy_files.append(rel.as_posix())

    # ------------------------------------------- cross-service configuration
    refs = []
    for p, rel in files:
        in_frontend = any(part in ("frontend", "client", "web", "ui") for part in rel.parts[:-1])
        is_cfg = rel.name.startswith(".env") or rel.name.startswith("vite.config") or "config" in rel.name
        if in_frontend and is_cfg and p.stat().st_size < 200_000:
            for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for m in URL_RE.finditer(line):
                    if m.group(1):
                        refs.append({"file": rel.as_posix(), "line": lineno, "url": m.group(0), "port": int(m.group(1))})
    if refs:
        profile.service_ports["frontend_api_refs"] = refs

    # ---------------------------------------------------------- module graph
    nodes: dict[str, GraphNode] = {}
    edges: set[tuple[str, str]] = set()
    for mod, (rel, v) in module_info.items():
        nodes[mod] = GraphNode(id=mod, kind="local", file=rel.as_posix())
    for mod, (rel, v) in module_info.items():
        pkg_parts = mod.split(".") if rel.name == "__init__.py" else mod.split(".")[:-1]
        for imp, level in v.imports:
            if level:
                base = pkg_parts[: len(pkg_parts) - (level - 1)] if level > 1 else pkg_parts
                target = ".".join([*base, imp]) if imp else ".".join(base)
            else:
                target = imp
            resolved = None
            probe = target
            while probe:
                if probe in nodes:
                    resolved = probe
                    break
                probe = probe.rpartition(".")[0]
            if resolved:
                if resolved != mod:
                    edges.add((mod, resolved))
            elif not level and target:
                top = target.split(".")[0]
                if top in third_party:
                    ext = f"pkg:{top}"
                    nodes.setdefault(ext, GraphNode(id=ext, kind="external"))
                    edges.add((mod, ext))
    profile.graph_nodes = list(nodes.values())
    profile.graph_edges = [GraphEdge(source=s, target=t) for s, t in sorted(edges)]
    return profile

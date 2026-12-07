"""Regression tests for mistakes RepoDoctor made on real repositories.

Each test reproduces, in miniature, a repository where RepoDoctor reported a problem that was not there,
missed the real one, or claimed more than it proved. The comment names the real-world case.
"""
from pathlib import Path

from repodoctor.agent.graph import describe_outcome
from repodoctor.analysis.import_map import declared_provider, import_key, package_for_import
from repodoctor.analysis.manifests import poetry_requirements, poetry_spec_to_pep508
from repodoctor.analysis.scanner import scan_repository
from repodoctor.diagnosis.classifier import diagnose_check
from repodoctor.models import CheckResult, Diagnosis, FailureKind, LadderResult, Level, RepoProfile, Status
from repodoctor.repair.actions import apply_edit
from repodoctor.repair.rules import RuleEngine, database_server, infer_env_value
from repodoctor.sandbox import LocalSandbox
from repodoctor.verify.ladder import VerificationLadder


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


# --------------------------------------------------------------------- imports
def test_faiss_is_provided_by_faiss_cpu(tmp_path):
    # PDF-GPT: `import faiss` with faiss-cpu declared. RepoDoctor added `faiss`, a different project with no
    # installable release, and broke the install it was meant to fix.
    write(tmp_path, {"requirements.txt": "faiss-cpu==1.7.4\n", "store.py": "import faiss\n"})
    assert scan_repository(tmp_path).undeclared_imports == {}
    assert declared_provider("faiss", {"faiss-gpu"}) == "faiss-gpu"
    assert declared_provider("cv2", {"opencv-python-headless"}) == "opencv-python-headless"


def test_framework_dependencies_are_not_undeclared(tmp_path):
    # campus-grid-backend / ingestify: `from starlette... import` in FastAPI apps, `kombu` with celery.
    write(tmp_path, {"requirements.txt": "fastapi\ncelery[redis]\n",
                     "app.py": "from starlette.responses import JSONResponse\nimport kombu\nimport redis\n"})
    assert scan_repository(tmp_path).undeclared_imports == {}


def test_extras_provide_their_packages(tmp_path):
    # QuiZee: PyJWT[crypto] installs cryptography.
    write(tmp_path, {"requirements.txt": "PyJWT[crypto]==2.15.1\npasslib[bcrypt]\n",
                     "auth.py": "import cryptography\nimport bcrypt\nimport jwt\n"})
    assert scan_repository(tmp_path).undeclared_imports == {}
    # Without the extra, cryptography really is undeclared.
    write(tmp_path, {"requirements.txt": "PyJWT==2.15.1\npasslib[bcrypt]\n"})
    assert scan_repository(tmp_path).undeclared_imports == {"cryptography": "cryptography"}


def test_namespace_packages_map_to_their_distribution(tmp_path):
    assert import_key("google.generativeai.types") == "google.generativeai"
    assert import_key("google.cloud.storage.blob") == "google.cloud.storage"
    assert package_for_import("google.generativeai") == "google-generativeai"
    assert package_for_import("google.cloud.storage") == "google-cloud-storage"
    assert package_for_import("google.protobuf") == "protobuf"
    write(tmp_path, {"requirements.txt": "google-generativeai\n",
                     "llm.py": "import google.generativeai as genai\nfrom google import genai as g2\n"})
    p = scan_repository(tmp_path)
    assert p.undeclared_imports == {"google.genai": "google-genai"}
    assert "google" not in p.used_imports and "google.generativeai" in p.used_imports


def test_imports_of_standalone_test_scripts_are_not_requirements(tmp_path):
    # QuiZee: cryptography was imported only by test_google_login.py, a script run as `python test_x.py`.
    write(tmp_path, {"requirements.txt": "fastapi\n", "main.py": "import fastapi\n",
                     "test_google_login.py": "import cryptography\n\nif __name__ == '__main__':\n    print('ok')\n"})
    p = scan_repository(tmp_path)
    assert p.undeclared_imports == {} and "cryptography" not in p.used_imports


# ------------------------------------------------------------ install failures

# microblog on Python 3.13: greenlet==3.0.1 and psycopg2-binary==2.9.9 predate it and fail to compile.
PIP_313 = """  ERROR: Failed building wheel for psycopg2-binary
error: failed-wheel-build-for-install

× Failed to build installable wheels for some pyproject.toml based projects
╰─> greenlet, psycopg2-binary"""


class FakeSandbox:
    kind = "local"

    def __init__(self, ws, current="3.13", installed=()):
        self.workspace, self.current, self.installed = ws, current, set(installed)

    def interpreter_version(self):
        return self.current

    def can_switch_python(self, version):
        return version in self.installed

    def in_project(self, cmd):
        return cmd


def install_failure(log):
    return CheckResult(level=Level.INSTALL, status=Status.FAIL, summary="dependency installation failed", log_tail=log)


def test_wheel_build_failure_is_a_python_version_problem_not_unknown():
    profile = RepoProfile(name="x", declared_deps={"greenlet": "==3.0.1", "psycopg2-binary": "==2.9.9"})
    diags = diagnose_check(install_failure(PIP_313), profile)
    assert {d.subject for d in diags} == {"greenlet", "psycopg2-binary"}  # never the word "installable"
    assert all(d.kind == FailureKind.PYTHON_VERSION and d.data["reason"] == "no_wheel" for d in diags)
    assert {d.data["spec"] for d in diags} == {"==3.0.1", "==2.9.9"}


def test_old_pin_runs_on_an_older_python_before_any_file_is_edited(tmp_path):
    write(tmp_path, {"requirements.txt": "greenlet==3.0.1\n"})
    profile = RepoProfile(name="x", declared_deps={"greenlet": "==3.0.1"})
    [d] = diagnose_check(install_failure(PIP_313.replace("psycopg2-binary", "greenlet")), profile)
    [a], _ = RuleEngine(FakeSandbox(tmp_path, installed={"3.11", "3.12"}), profile).plan([d])
    assert a.kind == "switch_python" and a.sandbox_changes == {"python": "3.12"} and not a.file_edits
    # No older interpreter: allow newer releases of that package rather than give up.
    [a], _ = RuleEngine(FakeSandbox(tmp_path), profile).plan([d])
    assert a.file_edits == [{"op": "set_requirement", "path": "requirements.txt", "package": "greenlet", "spec": ">=3.0.1"}]


def test_pin_older_than_every_release_for_this_python(tmp_path):
    # PDF-GPT on Python 3.12: faiss-cpu==1.7.4 exists, but only for Pythons up to 3.11.
    log = ("ERROR: Could not find a version that satisfies the requirement faiss-cpu==1.7.4 (from versions: 1.8.0, "
           "1.9.0, 1.16.1)\nERROR: No matching distribution found for faiss-cpu==1.7.4")
    write(tmp_path, {"requirements.txt": "faiss-cpu==1.7.4\n"})
    [d] = diagnose_check(install_failure(log), RepoProfile(name="x"))
    assert d.data["pin_predates_python"]
    [a], _ = RuleEngine(FakeSandbox(tmp_path, "3.12", {"3.11"}), RepoProfile(name="x")).plan([d])
    assert a.sandbox_changes == {"python": "3.11"}
    # Without 3.11, move the pin as little as possible (1.8.0), not to the newest release (1.16.1).
    [a], _ = RuleEngine(FakeSandbox(tmp_path, "3.12"), RepoProfile(name="x")).plan([d])
    assert a.file_edits[0]["spec"] == "==1.8.0"


def test_flat_layout_packaging_error_gets_a_packaging_fix(tmp_path):
    # campus-grid-backend: `pip install -e .` stops at "Multiple top-level packages ... ['migrations', 'campus_grid']".
    write(tmp_path, {"pyproject.toml": '[project]\nname = "campus-grid"\ndependencies = ["fastapi"]\n'})
    log = "error: Multiple top-level packages discovered in a flat-layout: ['migrations', 'campus_grid']."
    [d] = diagnose_check(install_failure(log), RepoProfile(name="x"))
    assert d.kind == FailureKind.PACKAGING_INVALID
    [a], _ = RuleEngine(FakeSandbox(tmp_path), RepoProfile(name="x")).plan([d])
    apply_edit(tmp_path, a.file_edits[0])
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert 'include = ["campus_grid*"]' in text and "migrations*" not in text


def test_requires_python_beyond_this_machine_is_an_environment_limit():
    log = "ERROR: Package 'app' requires a different Python: 3.13.1 not in '<4.0,>=3.14'"
    [d] = diagnose_check(install_failure(log), RepoProfile(name="x"))
    assert d.kind == FailureKind.PYTHON_VERSION and d.data["environment"]


# --------------------------------------------------------------------- poetry
POETRY = """[tool.poetry]
name = "fastapi-realworld-example-app"
version = "0.0.0"

[tool.poetry.dependencies]
python = "^3.9"
fastapi = "^0.79.1"
passlib = { version = "^1.7", extras = ["bcrypt"] }

[tool.poetry.dev-dependencies]
httpx = "^0.23.0"
asgi-lifespan = "^1.0.1"

[build-system]
requires = ["poetry-core"]
build-backend = "poetry.core.masonry.api"
"""


def test_poetry_application_is_installed_by_its_dependencies(tmp_path):
    # fastapi-realworld-example-app: Poetry app with code in app/, no package named after the project.
    write(tmp_path, {"pyproject.toml": POETRY, "app/__init__.py": "", "app/main.py": "import fastapi\nimport bcrypt\n",
                     "tests/test_api.py": "import httpx\nimport asgi_lifespan\n\ndef test_x():\n    pass\n"})
    p = scan_repository(tmp_path)
    assert p.undeclared_imports == {}  # dev dependencies and Poetry extras count
    assert poetry_spec_to_pep508("^0.79.1") == ">=0.79.1,<0.80" and poetry_spec_to_pep508("~1.2") == ">=1.2,<1.3"
    assert "passlib[bcrypt]>=1.7,<2" in poetry_requirements(tmp_path)
    cmd = VerificationLadder(LocalSandbox(workspace=tmp_path), p).install_command()
    assert "-e ." not in cmd and "pyproject-deps.txt" in cmd
    assert "fastapi>=0.79.1,<0.80" in (tmp_path / ".repodoctor" / "pyproject-deps.txt").read_text(encoding="utf-8")


def test_new_dependency_goes_into_poetry_not_a_new_requirements_file(tmp_path):
    write(tmp_path, {"pyproject.toml": POETRY, "app/main.py": "import tabulate\n"})
    p = scan_repository(tmp_path)
    d = Diagnosis(kind=FailureKind.MISSING_MODULE, level=Level.IMPORT, subject="tabulate", message="m")
    [a], _ = RuleEngine(FakeSandbox(tmp_path), p).plan([d])
    assert a.file_edits[0]["path"] == "pyproject.toml"
    apply_edit(tmp_path, a.file_edits[0])
    assert 'tabulate = "*"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert not (tmp_path / "requirements.txt").exists()
    apply_edit(tmp_path, {"op": "set_requirement", "path": "pyproject.toml", "package": "passlib", "spec": "==1.7.4"})
    assert 'passlib = { version = "1.7.4", extras = ["bcrypt"] }' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")


# ---------------------------------------------------------------- entrypoints
def test_app_factory_streamlit_django_and_package_scripts(tmp_path):
    flask_factory = {"requirements.txt": "flask\n", "wsgi.py": "from pkg import create_app\n\napp = create_app()\n",
                     "pkg/__init__.py": "from flask import Flask\n\ndef create_app():\n    return Flask(__name__)\n"}
    p = scan_repository(write(tmp_path / "factory", flask_factory))
    assert p.entrypoints[0]["command"] == "python -m flask --app wsgi:app run --port 8765"
    p = scan_repository(write(tmp_path / "st", {"requirements.txt": "streamlit\n",
                                               "streamlit_app.py": "import streamlit as st\nimport pandas\nst.title('x')\n"}))
    assert p.entrypoints[0]["command"].startswith("python -m streamlit run streamlit_app.py")
    assert p.undeclared_imports == {}  # pandas ships with streamlit
    django = {"requirements.txt": "django\n", "manage.py": (
        "import os, sys\n\ndef main():\n    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'site_cfg.settings')\n"
        "    from django.core.management import execute_from_command_line\n    execute_from_command_line(sys.argv)\n\n"
        "if __name__ == '__main__':\n    main()\n"), "site_cfg/__init__.py": "", "site_cfg/settings.py": "DEBUG = True\n"}
    p = scan_repository(write(tmp_path / "dj", django))
    assert p.entrypoints[0]["command"] == "python manage.py runserver 127.0.0.1:8765 --noreload"
    assert next(e for e in p.env_vars if e.name == "DJANGO_SETTINGS_MODULE").default == "site_cfg.settings"
    # flaskr-tdd: project/app.py imports `from project import models`, so it only runs as a module.
    pkg_script = {"requirements.txt": "click\n", "project/__init__.py": "", "project/models.py": "",
                  "project/app.py": "from project import models\nimport click\n\nif __name__ == '__main__':\n    print(1)\n"}
    p = scan_repository(write(tmp_path / "flaskr", pkg_script))
    assert p.entrypoints[0]["command"] == "python -m project.app"


def test_src_folder_that_is_a_package_is_not_a_source_root(tmp_path):
    # mlproject: `from src.utils import x` with src/__init__.py; the src/ layout guess produced a module named "".
    write(tmp_path, {"requirements.txt": "", "src/__init__.py": "", "src/utils.py": "", "app.py": "from src import utils\n"})
    p = scan_repository(tmp_path)
    assert "" not in p.importable_modules and "src.utils" in p.importable_modules


def test_uv_workspace_member_and_js_workspaces(tmp_path):
    # full-stack-fastapi-template: root pyproject only names the backend member; frontend deps live in frontend/.
    write(tmp_path, {
        "pyproject.toml": '[tool.uv.workspace]\nmembers = ["backend"]\n',
        "backend/pyproject.toml": '[project]\nname = "app"\ndependencies = ["fastapi"]\n',
        "backend/app/__init__.py": "", "backend/app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
        "package.json": '{"workspaces": ["frontend"]}',
        "frontend/package.json": '{"dependencies": {"react": "^19"}}',
        "frontend/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
        "frontend/src/main.tsx": "import React from 'react'\nimport { Button } from '@/components/button'\n"})
    p = scan_repository(tmp_path)
    assert p.python_root == "backend" and p.undeclared_imports == {}


# ------------------------------------------------------------------- database
def test_pydantic_settings_fields_are_environment_variables(tmp_path):
    # streamline-chat-backend: DATABASE_URL declared as a BaseSettings field, never with os.getenv.
    write(tmp_path, {"requirements.txt": "pydantic-settings\nsqlalchemy\nasyncpg\n", "app/core/config.py": (
        "from pydantic_settings import BaseSettings\n\nclass Settings(BaseSettings):\n"
        "    DATABASE_URL: str = 'postgresql+asyncpg://u:p@db:5432/x'\n    SECRET_KEY: str\n"),
        "app/db.py": "from sqlalchemy.ext.asyncio import create_async_engine\n"})
    p = scan_repository(tmp_path)
    env = {e.name: e for e in p.env_vars}
    assert env["DATABASE_URL"].default.startswith("postgresql") and env["SECRET_KEY"].required
    assert p.database.url_env == "DATABASE_URL"


def test_postgres_project_is_never_given_sqlite(tmp_path):
    # ingestify: a PostgreSQL app reported "verified" after RepoDoctor pointed it at SQLite.
    prof = RepoProfile(name="x", declared_deps={"psycopg2-binary": ""})
    assert database_server(prof) == "postgres"
    assert infer_env_value("DATABASE_URL", prof)[0].startswith("postgresql://")
    assert infer_env_value("DATABASE_URL", RepoProfile(name="x"))[0].startswith("sqlite")


def test_unreachable_database_server_is_an_environment_limit():
    check = CheckResult(level=Level.DATABASE, status=Status.FAIL,
                        summary="cannot reach localhost:5432", log_tail="cannot reach localhost:5432: Connection refused")
    [d] = diagnose_check(check, RepoProfile(name="x"))
    assert d.data["environment"] and "PostgreSQL" in d.message
    assert RuleEngine(FakeSandbox(Path(".")), RepoProfile(name="x")).plan([d])[0] == []  # nothing to "fix"


def test_database_url_computed_in_code_is_not_checked_rather_than_failed(tmp_path):
    # flaskr-tdd: url = os.getenv("DATABASE_URL", f"sqlite:///{path}") works; nothing is missing.
    write(tmp_path, {"requirements.txt": "flask-sqlalchemy\n", "app.py": (
        "import os\nfrom flask_sqlalchemy import SQLAlchemy\nbase = os.getcwd()\n"
        "url = os.getenv('DATABASE_URL', f'sqlite:///{base}/x.db')\n")})
    p = scan_repository(tmp_path)
    check = VerificationLadder(LocalSandbox(workspace=tmp_path), p).check_database()
    assert check.status == Status.NA and check.summary.startswith("not checked")


# --------------------------------------------------------------------- deploy
def test_dockerfile_uses_compose_build_context_and_service_base_images(tmp_path):
    write(tmp_path, {
        "compose.yml": "services:\n  backend:\n    build:\n      context: .\n      dockerfile: backend/Dockerfile\n",
        "backend/Dockerfile": "FROM python:3.12\nCOPY ./backend/app /app\nCMD [\"python\", \"-m\", \"app\"]\n",
        "backend/app/__init__.py": "",
        "db/Dockerfile": "FROM postgres:16\nCOPY init.sql /docker-entrypoint-initdb.d/\n", "db/init.sql": "",
        "worker/Dockerfile": "FROM python:3.12\nRUN pip install x\n"})
    p = scan_repository(tmp_path)
    check = VerificationLadder(LocalSandbox(workspace=tmp_path), p).check_deploy()
    problems = check.details.get("problems", [])
    assert [pr["file"] for pr in problems] == ["worker/Dockerfile"]  # a python image with no CMD really is broken


# ------------------------------------------------------------------- verdicts
def test_verdict_names_what_was_and_was_not_proven():
    # QuiZee said "Proven up to rung 5/6 (Tests pass)" although it has no pytest suite.
    lad = LadderResult(checks=[
        CheckResult(level=Level.INSTALL, status=Status.PASS, summary="ok"),
        CheckResult(level=Level.IMPORT, status=Status.PASS, summary="ok"),
        CheckResult(level=Level.START, status=Status.PASS, summary="ok"),
        CheckResult(level=Level.DATABASE, status=Status.FAIL, summary="cannot reach localhost:5432"),
        CheckResult(level=Level.TESTS, status=Status.NA, summary="no test suite found"),
        CheckResult(level=Level.DEPLOY, status=Status.FAIL, summary="docker-compose.yml is not valid YAML")])
    env = Diagnosis(kind=FailureKind.DB_UNREACHABLE, level=Level.DATABASE, message="a running PostgreSQL server",
                    data={"environment": True})
    claim = describe_outcome(lad, [env])
    assert "Tests pass" not in claim.split("Not applicable")[0]
    assert "Failing: deployment configuration valid" in claim and "database connection works (" not in claim
    assert "does not provide: a running PostgreSQL server" in claim and "no test suite found" in claim


def test_import_only_success_is_not_called_runnable():
    # Context-Compression / demo-uber: "Verified runnable" when nothing was executed.
    lad = LadderResult(checks=[
        CheckResult(level=Level.INSTALL, status=Status.PASS, summary="ok"),
        CheckResult(level=Level.IMPORT, status=Status.PASS, summary="ok"),
        CheckResult(level=Level.START, status=Status.NA, summary="no runnable entrypoint detected"),
        CheckResult(level=Level.TESTS, status=Status.NA, summary="no test suite found")])
    assert describe_outcome(lad, []).startswith("Verified importable, not run")


def test_start_command_declared_by_the_author(tmp_path):
    # microblog: the app lives in microblog.py; .flaskenv and the Procfile say how to run it.
    write(tmp_path, {"requirements.txt": "flask\n", "microblog.py": "from app import create_app\napp = create_app()\n",
                     "app/__init__.py": "from flask import Flask\n\ndef create_app():\n    return Flask(__name__)\n",
                     "Procfile": "web: flask db upgrade; gunicorn microblog:app\n"})
    [e] = scan_repository(tmp_path).entrypoints
    assert e["command"] == "python -m flask --app microblog:app run --port 8765" and e["declared_by"] == "Procfile"


def test_pip_check_ignores_conflicts_of_repodoctors_own_pytest(tmp_path):
    # PDF-GPT / microblog: the sandbox's pytest wants packaging>=24; the project pins packaging 23.2 via streamlit.
    lad = VerificationLadder(LocalSandbox(workspace=tmp_path), RepoProfile(name="x", declared_deps={"streamlit": ""}))
    assert not lad._broken_beyond_harness("pytest 9.1.1 has requirement packaging>=24, but you have packaging 23.2.")
    assert lad._broken_beyond_harness("flask 3.0 has requirement werkzeug>=3, but you have werkzeug 2.0.")
    lad.profile.declared_deps["pytest"] = "==8.0"  # declared by the project: its conflict is real
    assert lad._broken_beyond_harness("pytest 8.0 has requirement packaging>=24, but you have packaging 23.2.")


def test_deploy_failure_names_the_problem(tmp_path):
    write(tmp_path, {"docker-compose.yml": "services:\n  api:\n    environment:\n      A: 1\n      SEED:${X}\n    depends_on:\n"})
    p = scan_repository(tmp_path)
    check = VerificationLadder(LocalSandbox(workspace=tmp_path), p).check_deploy()
    assert check.status == Status.FAIL and check.summary.startswith("docker-compose.yml is not valid YAML")


def test_clean_room_keeps_files_the_repository_commits_despite_ignore_rules(tmp_path):
    # flaskr-tdd: the repository commits test.db and a test asserts it exists. The workspace's own excludes
    # (*.db) dropped it from the baseline, so the clean room failed a test the repository passes.
    import subprocess

    from repodoctor.agent.workspace import acquire
    from repodoctor.repair.patch import diff, snapshot
    from repodoctor.verify.cleanroom import export_tree

    src = write(tmp_path / "src", {"app.py": "x = 1\n", "test.db": "data", ".gitignore": "*.db\n"})
    for cmd in (["init", "-q"], ["add", "-A"], ["add", "-f", "test.db"],
                ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", "-C", str(src), *cmd], check=True, capture_output=True)
    ws = acquire(str(src), "run1", tmp_path / "runs")
    base = snapshot(ws)
    (ws / "test.db").write_text("changed by a test run", encoding="utf-8")
    room = tmp_path / "room"
    export_tree(ws, room)
    assert (room / "test.db").is_file()
    patch, files = diff(ws, base)
    assert files == [] and "test.db" not in patch  # runtime database churn is not a repair


def test_missing_system_headers_are_the_machines_gap_not_an_old_pin(tmp_path):
    # flask-realworld: unpinned psycopg2 failed on `pg_config.h: No such file`. RepoDoctor blamed an old pin
    # and switched Python twice; no interpreter helps, the machine lacks libpq's headers.
    log = ("      ./psycopg/psycopg.h:30:10: fatal error: pg_config.h: No such file or directory\n"
           "      compilation terminated.\n"
           "  Building wheel for psycopg2 (pyproject.toml): finished with status 'error'\nFailed to build psycopg2\n")
    profile = RepoProfile(name="x", declared_deps={"psycopg2": ""})
    [d] = diagnose_check(install_failure(log), profile)
    assert d.data["environment"] and d.data["reason"] == "system_build_dependency"
    assert "pg_config" in d.message and "predates" not in d.message
    assert RuleEngine(FakeSandbox(tmp_path, "3.13"), profile).plan([d])[0] == []


def test_unpinned_build_failure_does_not_blame_a_pin():
    log = "Failed to build somepkg\n"
    [d] = diagnose_check(install_failure(log), RepoProfile(name="x", declared_deps={"somepkg": ">=1"}))
    assert "predates" not in d.message


def test_poetry_lock_versions_win_over_caret_ranges(tmp_path):
    # fastapi-realworld: `pytest-cov = "^3.0"` resolved to a release incompatible with the project's pytest;
    # `poetry install` would have installed the versions in poetry.lock.
    write(tmp_path, {"pyproject.toml": '[tool.poetry]\nname = "x"\n[tool.poetry.dependencies]\npython = "^3.9"\n'
                                       'fastapi = "^0.79.1"\n[tool.poetry.dev-dependencies]\npytest-cov = "^3.0"\n',
                     "poetry.lock": '[[package]]\nname = "fastapi"\nversion = "0.79.1"\n\n'
                                    '[[package]]\nname = "pytest-cov"\nversion = "3.0.0"\n'})
    assert poetry_requirements(tmp_path) == ["fastapi==0.79.1", "pytest-cov==3.0.0"]


def test_app_object_built_inside_a_function_is_not_an_entrypoint(tmp_path):
    # fastapi-realworld: `application = FastAPI()` inside get_application(); the module-level name is `app`.
    write(tmp_path, {"requirements.txt": "fastapi\n", "app/__init__.py": "",
                     "app/main.py": "from fastapi import FastAPI\n\ndef get_application():\n"
                                    "    application = FastAPI()\n    return application\n\napp = get_application()\n"})
    commands = [e["command"] for e in scan_repository(tmp_path).entrypoints]
    assert not any(":application" in c for c in commands)
    assert any("app.main:app" in c for c in commands), commands


def test_env_values_come_from_the_authors_ci_before_guesses(tmp_path):
    # fastapi-tdd-docker: CI runs the tests with `-e DATABASE_URL=sqlite://sqlite.db`; the compose value points at
    # the `web-db` service, which does not exist outside Docker.
    from repodoctor.repair.rules import author_env_values

    write(tmp_path, {".github/workflows/main.yml": "      - run: docker run -e DATABASE_URL=sqlite://sqlite.db "
                                                   "-e API=http://web-db:5432/x -e TOKEN=${{ secrets.T }} img\n"})
    assert author_env_values(tmp_path) == {"DATABASE_URL": "sqlite://sqlite.db"}


def test_missing_header_is_blamed_only_on_the_package_whose_build_needed_it():
    # microblog on 3.13: greenlet and psycopg2-binary (both exact pins) failed to build; only psycopg2's build
    # wanted pg_config.h, and both pins simply predate the interpreter.
    log = ("  Building wheel for greenlet (pyproject.toml): started\n  error: greenlet thing\n"
           "  Building wheel for greenlet (pyproject.toml): finished with status 'error'\n"
           "  Building wheel for psycopg (pyproject.toml): started\n"
           "      fatal error: pg_config.h: No such file or directory\n"
           "  Building wheel for psycopg (pyproject.toml): finished with status 'error'\n"
           "Failed to build greenlet psycopg\n")
    profile = RepoProfile(name="x", declared_deps={"greenlet": "==3.0.1", "psycopg": ""})
    diags = {d.subject: d for d in diagnose_check(install_failure(log), profile)}
    assert diags["greenlet"].data["reason"] == "no_wheel"
    assert diags["psycopg"].data["reason"] == "system_build_dependency"


def test_vector_store_path_is_not_a_database_server(tmp_path):
    # PDF-GPT: VECTOR_DB_PATH is a FAISS folder; the database rung asked for a database URL.
    write(tmp_path, {"requirements.txt": "faiss-cpu\n",
                     "app.py": "import os\nPATH = os.environ['VECTOR_DB_PATH']\n"})
    assert scan_repository(tmp_path).database.url_env is None

"""Full-stack repositories that keep the Python API in a subfolder (backend/ next to frontend/).

The API's own modules import each other by flat names (`from models import User`), which only resolve
with backend/ as the working directory, and its requirements.txt lives there too.
"""
from pathlib import Path

import pytest

from repodoctor.analysis.manifests import find_python_root
from repodoctor.analysis.scanner import scan_repository
from repodoctor.models import CheckResult, LadderResult, Level, Status
from repodoctor.repair.rules import RuleEngine, _primary_manifest
from repodoctor.sandbox import LocalSandbox
from repodoctor.verify.cleanroom import export_tree
from repodoctor.verify.ladder import VerificationLadder

FULLSTACK = {
    "backend/requirements.txt": "fastapi==0.111.0\nsqlalchemy==2.0.31\n",
    "backend/requirements-dev.txt": "-r requirements.txt\nhttpx==0.27.0\n",
    "backend/runtime.txt": "python-3.11.9\n",
    "backend/main.py": "from fastapi import FastAPI\nfrom models import User\nfrom routers import quiz\n\napp = FastAPI()\n",
    "backend/models/__init__.py": "from sqlalchemy.orm import DeclarativeBase\n",
    "backend/routers/__init__.py": "",
    "backend/routers/quiz.py": "from crud.quiz import get_quiz\nfrom schemas import QuizOut\n",
    "backend/crud/__init__.py": "",
    "backend/crud/quiz.py": "def get_quiz():\n    return 1\n",
    "backend/schemas.py": "QuizOut = dict\n",
    # A helper reached through sys.path.insert(), as test scripts and tools often do.
    "backend/tools/make_sample_papers.py": "X = 1\n",
    "backend/seed.py": "import sys\nsys.path.insert(0, 'tools')\nimport make_sample_papers\n",
    "backend/Dockerfile": 'FROM python:3.11\nCOPY . .\nCMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port 8000"]\n',
    "frontend/package.json": '{"name": "web", "scripts": {"dev": "vite"}}\n',
    "frontend/vite.config.js": "export default { server: { proxy: { '/api': 'http://localhost:8000' } } }\n",
    "docs/load-testing/prep.py": "import requests\n",
}


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("files, expected", [
    ({"backend/requirements.txt": "", "frontend/package.json": "{}"}, "backend"),
    ({"requirements.txt": "", "backend/requirements.txt": ""}, ""),                 # the root wins
    ({"docs/requirements.txt": "", "app.py": ""}, ""),                                # docs tooling is not the project
    ({"api/pyproject.toml": "", "worker/requirements.txt": ""}, "api"),               # two candidates: the backend-like name
    ({"one/requirements.txt": "", "two/requirements.txt": ""}, ""),                   # ambiguous: stay at the root
])
def test_find_python_root(tmp_path, files, expected):
    assert find_python_root(write(tmp_path, files)) == expected


def test_scan_finds_the_api_in_its_subfolder(tmp_path):
    p = scan_repository(write(tmp_path, FULLSTACK))
    assert p.python_root == "backend"
    assert p.manifests == ["backend/requirements-dev.txt", "backend/requirements.txt"]
    assert p.python_requires == "3.11.9"
    # The project's own modules are not PyPI packages to declare.
    assert p.undeclared_imports == {}
    assert {"main", "models", "routers.quiz", "crud.quiz", "schemas"} <= set(p.importable_modules)
    assert not any(m.startswith(("docs", "tools", "backend.")) for m in p.importable_modules)
    entry = p.entrypoints[0]
    assert entry["file"] == "backend/main.py" and entry["command"].startswith("python -m uvicorn main:app")
    # 8765 is only where RepoDoctor starts the app to probe it; the Dockerfile says the app listens on 8000,
    # which is where the frontend points: no mismatch, and no "fix" that rewrites vite.config.js.
    assert p.service_ports["backend"] == 8000
    assert all(r["port"] == 8000 for r in p.service_ports["frontend_api_refs"])


def test_probe_port_is_not_reported_as_the_app_port(tmp_path):
    files = {k: v for k, v in FULLSTACK.items() if k != "backend/Dockerfile"}
    assert "backend" not in scan_repository(write(tmp_path, files)).service_ports


def test_install_and_checks_run_from_the_project_folder(tmp_path):
    root = write(tmp_path, FULLSTACK)
    profile = scan_repository(root)
    sb = LocalSandbox(workspace=root, project_dir=profile.python_root)
    install = VerificationLadder(sb, profile).install_command()
    # pip runs from the root with the folder in the path; requirements-dev.txt pulls requirements.txt in itself.
    assert install == "python -m pip install --no-input -r backend/requirements-dev.txt"
    assert sb.in_project("python -m pytest -q") == f"cd {sb.quote('backend')} && python -m pytest -q"
    assert LocalSandbox(workspace=root).in_project("python x.py") == "python x.py"


def test_project_env_file_is_loaded(tmp_path):
    root = write(tmp_path, {**FULLSTACK, ".env": "A=root\nB=root\n", "backend/.env": "B=backend\n"})
    env = LocalSandbox(workspace=root, project_dir="backend").runtime_env()
    assert env["A"] == "root" and env["B"] == "backend"


def test_repairs_edit_the_project_folder(tmp_path):
    root = write(tmp_path, {**FULLSTACK, "backend/config.py": "import os\nKEY = os.environ['SECRET_KEY']\n"})
    assert _primary_manifest(root, "backend") == "backend/requirements.txt"
    profile = scan_repository(root)
    rules = RuleEngine(LocalSandbox(workspace=root, project_dir="backend"), profile)
    action = rules.fix_env_vars([])
    assert {e["path"] for e in action.file_edits} == {"backend/.env", "backend/.env.example"}


def _check(level, status):
    return CheckResult(level=level, status=status, summary="")


def test_nothing_run_is_not_verified():
    # What an empty clean room looked like: install "passed" with nothing to install, the rest not applicable.
    vacuous = LadderResult(checks=[_check(Level.INSTALL, Status.PASS)] + [
        _check(level, Status.NA) for level in (Level.IMPORT, Level.START, Level.DATABASE, Level.TESTS, Level.DEPLOY)])
    assert vacuous.all_green and not vacuous.verified
    ran = LadderResult(checks=[_check(Level.INSTALL, Status.PASS), _check(Level.IMPORT, Status.PASS)])
    assert ran.verified


def test_clean_room_refuses_to_copy_nothing(tmp_path):
    ws = write(tmp_path / "ws", {"app.py": "print(1)\n"})  # not a git repository: git ls-files fails
    with pytest.raises(RuntimeError, match="clean room"):
        export_tree(ws, tmp_path / "room")


def test_ladder_imports_and_starts_the_app_from_its_folder(tmp_path):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    root = write(tmp_path, {
        "backend/requirements.txt": "",
        # `import handlers` only resolves with backend/ as the working directory.
        "backend/handlers.py": "from http.server import BaseHTTPRequestHandler\n"
                               "class H(BaseHTTPRequestHandler):\n"
                               "    def do_GET(self):\n        self.send_response(200); self.end_headers()\n",
        "backend/server.py": f"import os\nfrom http.server import HTTPServer\nfrom handlers import H\n"
                             f"PORT = int(os.getenv('PORT', '{port}'))\n"
                             "if __name__ == '__main__':\n    HTTPServer(('127.0.0.1', PORT), H).serve_forever()\n",
        "frontend/package.json": "{}\n",
    })
    profile = scan_repository(root)
    assert profile.entrypoints[0]["command"] == "python server.py"
    ladder = VerificationLadder(LocalSandbox(workspace=root, project_dir=profile.python_root), profile, start_wait=2)
    imports = ladder.check_import()
    assert imports.status == Status.PASS, imports.log_tail
    start = ladder.check_start()
    assert start.status == Status.PASS and "answered HTTP 200" in start.summary, start.log_tail


def test_standalone_test_scripts_are_not_given_to_pytest(tmp_path):
    root = write(tmp_path, {
        "requirements.txt": "",
        "app.py": "X = 1\n",
        "test_app.py": "from app import X\n\ndef test_x():\n    assert X == 1\n",
        # Script-style "tests": importing them runs them (here: they would wait on a live server).
        "test_live_api.py": "import urllib.request\nurllib.request.urlopen('http://localhost:8000').read()\n",
        "test_flow.py": "def test_flow():\n    pass\n\nif __name__ == '__main__':\n    test_flow()\n",
        "test_marked.py": "import pytest\n\ndef test_m():\n    pass\n\nif __name__ == '__main__':\n    pytest.main()\n",
    })
    p = scan_repository(root)
    assert p.test_files == ["test_app.py", "test_marked.py"] and p.static_test_count == 2
    assert p.test_scripts == ["test_flow.py", "test_live_api.py"]
    result = VerificationLadder(LocalSandbox(workspace=root), p).check_tests()
    assert "test_app.py test_marked.py" in result.command and "test_live_api" not in result.command
    assert result.details["tests"] == 2


def test_only_scripts_means_no_pytest_suite(tmp_path):
    root = write(tmp_path, {"requirements.txt": "", "test_flow.py": "if __name__ == '__main__':\n    print(1)\n"})
    p = scan_repository(root)
    assert p.test_framework is None
    result = VerificationLadder(LocalSandbox(workspace=root), p).check_tests()
    assert result.status == Status.NA and "1 test script" in result.summary


def test_clean_room_keeps_the_shipped_lockfile_but_the_patch_ignores_its_churn(tmp_path):
    from repodoctor.repair.patch import diff, snapshot

    ws = write(tmp_path / "ws", {"frontend/package.json": "{}\n", "frontend/package-lock.json": '{"v": 1}\n',
                                 "frontend/Dockerfile": "FROM node:20\nCOPY package.json package-lock.json* ./\n"})
    base = snapshot(ws)
    (ws / "frontend/package-lock.json").write_text('{"v": 2}\n', encoding="utf-8")   # npm install rewrote it
    write(ws, {"api/package-lock.json": "{}\n"})                                       # ...or created one
    assert diff(ws, base) == ("", [])
    files = export_tree(ws, tmp_path / "room")
    assert "frontend/package-lock.json" in files and "api/package-lock.json" not in files


def test_workspace_git_never_touches_the_enclosing_repository(tmp_path):
    """Windows: deleting a clone's .git left read-only pack files behind, so the workspace had a .git folder that was
    not a repository. git then used the enclosing RepoDoctor checkout, where runs/ is ignored: the baseline commit
    landed there, the clean room saw no files and "passed", and a rollback would `reset --hard` that checkout."""
    import subprocess

    from repodoctor.fsutil import force_rmtree
    from repodoctor.repair.patch import diff, snapshot

    outer = tmp_path / "RepoDoctor"
    outer.mkdir()

    def outer_git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=outer, check=True,
                              capture_output=True, text=True).stdout

    outer_git("init", "-q")
    (outer / ".gitignore").write_text("runs/\n", encoding="utf-8")
    outer_git("add", ".")
    outer_git("commit", "-qm", "init")
    ws = write(outer / "runs" / "r1" / "workspace", {"app.py": "import requests\n", "requirements.txt": "requests\n"})
    leftover = ws / ".git" / "objects" / "pack" / "pack-1.pack"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("", encoding="utf-8")
    leftover.chmod(0o444)

    base = snapshot(ws)
    assert outer_git("log", "--oneline").count("\n") == 1          # nothing committed to the enclosing repo
    assert sorted(export_tree(ws, tmp_path / "room")) == ["app.py", "requirements.txt"]
    (ws / "app.py").write_text("import requests  # fixed\n", encoding="utf-8")
    assert diff(ws, base)[1] == ["app.py"]

    force_rmtree(ws / ".git")                                       # read-only pack files are deleted too
    assert not (ws / ".git").exists()


def test_db_probe_uses_the_async_engine_for_async_drivers(tmp_path):
    """postgresql+asyncpg:// through a sync engine failed with MissingGreenlet before reaching the server,
    and a missing driver used to count as a pass."""
    import json
    import socket
    import subprocess
    import sys

    from repodoctor.verify.probes import DB_PROBE

    with socket.socket() as srv:                      # something listening, so the TCP check passes
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        port = srv.getsockname()[1]
        write(tmp_path, {"probe.py": DB_PROBE, "db.json": json.dumps({"url_env": "DATABASE_URL", "expected_tables": []})})
        url = f"postgresql+nosuchasyncdriver_xyz://u:p@127.0.0.1:{port}/d"
        probe = tmp_path / "probe.py"
        for driver_url in (url, url.replace("nosuchasyncdriver_xyz", "asyncpg")):
            out = subprocess.run([sys.executable, str(probe), str(tmp_path / "db.json")], capture_output=True, text=True,
                                 timeout=60, env={**__import__("os").environ, "DATABASE_URL": driver_url}).stdout
            res = json.loads(out.split("@@REPODOCTOR@@", 1)[1])
            assert res["ok"] is False and "MissingGreenlet" not in res["error"], res


def test_missing_time_zone_data_is_fixed_with_tzdata(tmp_path):
    """Windows has no system time-zone database: zoneinfo raises ZoneInfoNotFoundError until `tzdata` is installed."""
    from repodoctor.diagnosis.classifier import diagnose_check

    root = write(tmp_path, {**FULLSTACK, "backend/clock.py": "from zoneinfo import ZoneInfo\nIST = ZoneInfo('Asia/Kolkata')\n"})
    profile = scan_repository(root)
    log = ("[project] main: ZoneInfoNotFoundError: 'No time zone found with key Asia/Kolkata'\n"
           "zoneinfo._common.ZoneInfoNotFoundError: 'No time zone found with key Asia/Kolkata'")
    diags = diagnose_check(CheckResult(level=Level.IMPORT, status=Status.FAIL, summary="", log_tail=log), profile)
    assert [(d.kind.value, d.subject) for d in diags] == [("missing_module", "tzdata")]
    actions, _ = RuleEngine(LocalSandbox(workspace=root, project_dir="backend"), profile).plan(diags)
    assert actions[0].file_edits == [{"op": "add_requirement", "path": "backend/requirements.txt", "package": "tzdata"}]

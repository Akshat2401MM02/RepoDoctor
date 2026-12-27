from repodoctor.analysis.import_map import package_for_import
from repodoctor.analysis.scanner import scan_repository


def test_import_name_mapping():
    assert package_for_import("yaml") == "PyYAML"
    assert package_for_import("dateutil.parser") == "python-dateutil"
    assert package_for_import("sklearn") == "scikit-learn"
    assert package_for_import("requests") == "requests"


def test_detects_undeclared_imports_with_correct_distribution(fixture_copy):
    p = scan_repository(fixture_copy("import_name_mismatch"))
    assert p.undeclared_imports == {"dateutil": "python-dateutil", "yaml": "PyYAML"}
    assert p.static_test_count == 1


def test_env_vars_required_vs_defaulted(fixture_copy):
    p = scan_repository(fixture_copy("missing_env_vars"))
    env = {e.name: e for e in p.env_vars}
    assert env["APP_SECRET_KEY"].required and env["CACHE_TTL_SECONDS"].required
    assert not env["LOG_LEVEL"].required and env["LOG_LEVEL"].default == "INFO"


def test_database_and_migrations_detected(fixture_copy):
    db = scan_repository(fixture_copy("db_migration")).database
    assert db.detected and "sqlite" in db.drivers
    assert db.migration_tool == "sql" and len(db.migration_files) == 2
    assert set(db.expected_tables) == {"users", "products"}
    assert db.default_url == "sqlite:///./app.db"


def test_entrypoint_and_port_detection(fixture_copy):
    p = scan_repository(fixture_copy("frontend_backend_mismatch"))
    assert p.entrypoints[0]["command"] == "python backend/server.py"
    assert p.service_ports["backend"] == 8001
    assert p.service_ports["frontend_api_refs"][0]["port"] == 5000


def test_module_graph(fixture_copy):
    p = scan_repository(fixture_copy("multi_failure_service"))
    edges = {(e.source, e.target) for e in p.graph_edges}
    assert ("service.render", "service.repo") in edges          # relative import resolved
    assert ("service.render", "pkg:yaml") in edges              # external dependency node
    assert ("app", "service.settings") in edges


def test_node_project(fixture_copy):
    p = scan_repository(fixture_copy("node_missing_dependency"))
    assert p.ecosystems == ["node"]
    assert p.undeclared_imports == {"node:lodash": "lodash"}


def test_paths_are_posix_style(fixture_copy):
    p = scan_repository(fixture_copy("broken_dockerfile"))
    assert "requirements/base.txt" in p.manifests
    assert all("\\" not in f for f in p.test_files + p.deploy_files)


def test_scan_never_enters_installed_packages(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {}, "workspaces": ["web"]}', encoding="utf-8")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"dependencies": {"left-pad": "1"}}', encoding="utf-8")
    (tmp_path / "web" / "index.js").write_text("require('left-pad'); require('chalk')", encoding="utf-8")
    installed = tmp_path / "node_modules" / "chalk"
    installed.mkdir(parents=True)
    (installed / "package.json").write_text('{"dependencies": {"chalk": "1"}}', encoding="utf-8")
    profile = scan_repository(tmp_path)
    assert profile.file_count == 3
    assert profile.undeclared_imports == {"node:chalk": "chalk"}

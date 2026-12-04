"""`repodoctor bench --repos`: repos-file parsing, pinned checkout and the benchmark orchestration.

No network: a local git repository stands in for GitHub, and the agents are stubbed.
"""
import json
import subprocess

import pytest

from repodoctor import cli
from repodoctor.eval import bench
from repodoctor.eval.realrepos import RepoSpec, checkout, load_repos_file, parse_repo_line
from repodoctor.models import Report


@pytest.mark.parametrize("line, url, ref", [
    ("https://github.com/psf/requests", "https://github.com/psf/requests", None),
    ("https://github.com/psf/requests.git  v2.32.3", "https://github.com/psf/requests.git", "v2.32.3"),
    ("psf/requests", "https://github.com/psf/requests", None),
    ("https://github.com/psf/requests/tree/main  # trailing comment", "https://github.com/psf/requests", "main"),
    ("  https://github.com/a/b/  abc123  ", "https://github.com/a/b", "abc123"),
    ("git@github.com:a/b.git", "git@github.com:a/b.git", None),
])
def test_parse_repo_line(line, url, ref):
    assert parse_repo_line(line) == RepoSpec(url, ref)


@pytest.mark.parametrize("line", ["", "   ", "# just a comment"])
def test_parse_blank_and_comments(line):
    assert parse_repo_line(line) is None


@pytest.mark.parametrize("line", ["file:///etc/passwd", "/etc", "https://x; rm -rf /", "https://github.com/a/b --upload-pack=x",
                                  "https://github.com/a/b main extra", "https://github.com/a/b/tree/main dev"])
def test_parse_rejects(line):
    with pytest.raises(ValueError):
        parse_repo_line(line)


def test_slug():
    assert RepoSpec("https://github.com/psf/requests.git").slug == "psf/requests"
    assert RepoSpec("https://github.com/psf/requests", "v2").slug == "psf/requests@v2"
    assert RepoSpec("git@github.com:a/b.git").slug == "a/b"


def test_load_repos_file(tmp_path):
    f = tmp_path / "repos.txt"
    f.write_text("# real repos\npsf/requests\n\nhttps://github.com/psf/requests\npallets/click 8.1.7\n", encoding="utf-8")
    assert load_repos_file(f) == [RepoSpec("https://github.com/psf/requests"),
                                  RepoSpec("https://github.com/pallets/click", "8.1.7")]
    f.write_text("psf/requests\nnot a url at all\n", encoding="utf-8")
    with pytest.raises(ValueError, match="repos.txt:2"):
        load_repos_file(f)
    f.write_text("# nothing\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no repositories"):
        load_repos_file(f)


@pytest.fixture
def git_repo(tmp_path):
    src = tmp_path / "upstream"
    src.mkdir()

    def git(*a):
        return subprocess.run(["git", *a], cwd=src, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q", "-b", "main")
    (src / "app.py").write_text("V = 1\n", encoding="utf-8")
    git("add", "."), git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    git("tag", "v1")
    (src / "app.py").write_text("V = 2\n", encoding="utf-8")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "two")
    return src, first, git("rev-parse", "HEAD")


def test_checkout_pins_commit(git_repo, tmp_path):
    src, first, second = git_repo
    assert checkout(str(src), None, tmp_path / "head") == second
    assert (tmp_path / "head" / "app.py").read_text(encoding="utf-8") == "V = 2\n"
    assert checkout(str(src), "v1", tmp_path / "tag") == first
    assert (tmp_path / "tag" / "app.py").read_text(encoding="utf-8") == "V = 1\n"
    # Re-checkout into an existing directory replaces it, even with read-only files (git packs on Windows).
    (tmp_path / "tag" / "app.py").chmod(0o444)
    assert checkout(str(src), None, tmp_path / "tag") == second
    assert (tmp_path / "tag" / "app.py").read_text(encoding="utf-8") == "V = 2\n"
    with pytest.raises(RuntimeError, match="git fetch failed"):
        checkout(str(src), "no-such-ref", tmp_path / "bad")


def test_run_benchmark_on_repos(git_repo, tmp_path, runs_dir, monkeypatch):
    src, _, second = git_repo
    seen, labels = [], []

    def fake_baseline(source, sandbox, label=None):
        seen.append(source)
        labels.append(label)
        return Report(run_id="b", repo=label, agent="baseline", sandbox="stub", claimed_success=True)

    class FakeAgent:
        def __init__(self, source, **kw):
            seen.append(source)
            labels.append(kw.get("label"))

        def run(self):
            raise RuntimeError("boom\ntraceback detail")

    monkeypatch.setattr(bench, "run_baseline", fake_baseline)
    monkeypatch.setattr(bench, "RepoDoctorAgent", FakeAgent)
    monkeypatch.setattr(bench, "checkout", lambda url, ref, dest: checkout(str(src), ref, dest)
                        if "good" in url else checkout(url, ref, dest))
    out = tmp_path / "results"
    progress = []
    result = bench.run_benchmark(repos=[RepoSpec("https://github.com/o/good"), RepoSpec("https://example.invalid/o/gone")],
                                 workers=2, out_dir=out, progress=progress.append)

    assert result["kind"] == "real" and len(progress) == 4
    good = next(f for f in result["fixtures"] if f["name"] == "o/good")
    assert good["commit"] == second
    gone = next(f for f in result["fixtures"] if f["name"] == "o/gone")
    assert gone["commit"] is None and "git fetch failed" in gone["error"]
    # Both agents got the same pinned local snapshot, not separate clones.
    assert len(seen) == 2 and seen[0] == seen[1] and seen[0].startswith(str(runs_dir))
    # ...but reports name the repository and commit, not the temporary checkout.
    assert labels == [f"https://github.com/o/good@{second[:12]}"] * 2
    rows = {(r["fixture"], r["agent"]): r for r in result["rows"]}
    assert rows["o/good", "baseline"]["false_claim"] is True and "error" not in rows["o/good", "baseline"]
    assert rows["o/good", "repodoctor"]["error"] == "RuntimeError: boom"
    assert rows["o/gone", "baseline"]["error"].startswith("RuntimeError: git fetch failed")
    assert result["summary"]["repodoctor"]["errors"] == 2
    assert json.loads((out / "latest.json").read_text(encoding="utf-8"))["kind"] == "real"
    md = (out / "latest.md").read_text(encoding="utf-8")
    assert "| Repository |" in md and f"`{second[:12]}`" in md and "error: RuntimeError: boom" in md


def test_cli_bench_repos_errors(tmp_path, capsys):
    assert cli.main(["bench", "--repos", str(tmp_path / "missing.txt")]) == 2
    with pytest.raises(SystemExit):
        cli.main(["bench", "--repos", "r.txt", "--fixtures", "logic_bug"])


def test_cli_bench_repos_passes_specs(tmp_path, monkeypatch):
    f = tmp_path / "repos.txt"
    f.write_text("psf/requests v2.32.3\n", encoding="utf-8")
    got = {}

    def fake_run(names, **kw):
        got.update(kw, names=names)
        return {"generated_at": "now", "sandbox": "docker", "llm": False, "kind": "real", "fixtures": [], "rows": [],
                "summary": {}}

    monkeypatch.setattr(bench, "run_benchmark", fake_run)
    assert cli.main(["bench", "--repos", str(f), "--sandbox", "docker", "--out", str(tmp_path / "o")]) == 0
    assert got["repos"] == [RepoSpec("https://github.com/psf/requests", "v2.32.3")]
    assert got["names"] is None and str(got["out_dir"]) == str(tmp_path / "o")

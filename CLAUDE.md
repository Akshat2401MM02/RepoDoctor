# RepoDoctor: context for Claude Code

Autonomous agent that makes broken repositories runnable and *proves* it with a 6-rung
verification ladder plus clean-room re-verification. Built as an internship-portfolio project.

## Layout
- `backend/repodoctor/`: Python package (CLI `repodoctor`)
  - `analysis/scanner.py`: AST repo intelligence, module dependency graph
  - `verify/ladder.py`: install → import → start → database → tests → deploy; `verify/probes.py` run inside the sandbox; `verify/cleanroom.py` rebuilds from the patch alone
  - `diagnosis/classifier.py`: log → typed `Diagnosis`
  - `repair/rules.py`: deterministic fixes; `repair/actions.py`: policy (tests/CI protected, command allowlist) + executor; `repair/llm.py`: optional LLM fallback
  - `agent/graph.py`: LangGraph state machine with git checkpoints and rollback on regression
  - `eval/baseline.py`, `eval/bench.py`: naive-agent baseline and claimed-vs-proven metrics;
    `eval/realrepos.py`: repos-file parsing and pinned shallow checkout for `bench --repos`
  - `api/`: FastAPI + SSE, SQLAlchemy (SQLite/Postgres), Redis worker
- `benchmarks/fixtures/`: 13 broken repos, each with `repodoctor.expect.json`
- `frontend/`: React + TypeScript dashboard (Vite, proxies /api to :8000)

## Commands
```
cd backend
pip install -e ".[dev]"
python -m pytest -q -m "not e2e"     # fast unit tests
python -m pytest -q -m e2e           # end-to-end agent runs (needs PyPI access)
ruff check repodoctor tests
repodoctor fix <fixture|git-url> --sandbox local
repodoctor bench --workers 3
repodoctor bench --repos ../benchmarks/repos.example.txt   # real GitHub URLs, results in benchmarks/results/real/
repodoctor serve                      # then: cd ../frontend && npm run dev
```

## Status
- Benchmark (reproduced identically on Linux and Windows): verified runnable 92% vs 23% for the
  naive baseline, false claims 0% vs 77%. Only `logic_bug` (a real code defect) stays unresolved, by design.
- Developed on Linux; Windows-native local sandbox works (developer runs on Windows / Python 3.14).
  Docker sandbox verified end to end on Linux (13 fixtures: 92% vs 31% verified, 0% vs 69% false claims; the baseline
  scores higher than in local mode because Docker honours removed_stdlib_module's Python 3.10 pin; 3 real repos: 3/3).
  It uses full python:X.Y images (C compiler) and mounts the host CA bundle.
- The LLM fallback has only been tested with a scripted fake client.
- `bench --repos` on 3 pinned real repos (local sandbox, Python 3.13): RepoDoctor 3/3 verified (itsdangerous by
  switching to Python 3.12, no file changes), 0 false claims; baseline 2/3 verified, 1 false claim.
  Results in `benchmarks/results/real/`.
- The local sandbox switches interpreters among locally installed Pythons (`pythonX.Y`, or `py -X.Y` on Windows).
- Full-stack repos with the API in a subfolder: `profile.python_root` (e.g. `backend`). pip runs from the root with
  `-r backend/requirements.txt`; import/start/database/tests/migrations run via `sandbox.in_project(cmd)` (`cd backend && …`).
- `LadderResult.verified` (not `all_green`) decides success: it also needs an import, start or tests rung to PASS.
- `test_*.py` files that are standalone scripts (own `__main__`, no pytest import) go to `profile.test_scripts` and
  are never handed to pytest (collecting them runs them).

- Credibility audit on 17 real repos (`benchmarks/repos.audit.txt`, `docs/credibility-audit.md`): 1/17 → 16/17
  correct verdicts, 0 false claims, 0 wrong edits. Regression tests in `tests/test_credibility.py`. Rules learned:
  static undeclared imports never edit manifests; never swap a server DB for SQLite; machine gaps are
  `data["environment"]`; "verified" needs start or tests, import-only is "verified importable, not run".

## Conventions
- Never let repairs edit tests, conftest or CI. That is a core design principle.
- Keep paths POSIX-style (`as_posix()`); quote shell args with `sandbox.quote()` (Windows uses cmd.exe).
- Read and write files with `encoding="utf-8"`.

## Next ideas
- Grow the real-repo sample in `benchmarks/repos.example.txt` (and show real-repo results in the dashboard)
- Database sidecar containers from docker-compose for the Postgres/MySQL rung

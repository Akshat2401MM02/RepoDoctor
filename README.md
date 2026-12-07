# RepoDoctor 🩺

**An autonomous agent that makes broken GitHub repositories runnable, and proves it.**

Most "AI fixes your repo" tools stop when `pip install` exits 0 and announce success. RepoDoctor treats "it works" as a claim that needs evidence. It climbs a six-rung **verification ladder** and only claims success once every applicable rung passes in a **clean-room rebuild** made from its own patch.

![Benchmark](docs/screenshots/benchmark.png)

## Results

The benchmark has 13 repositories, each deliberately broken in one of the ways listed in the problem statement, plus a healthy control and a real code defect. Both agents' end states are re-verified independently in a fresh sandbox.

| Metric | Naive agent | **RepoDoctor** |
|---|---|---|
| Verified runnable (clean room) | 23% | **92%** |
| **False claims** (said "works", it doesn't) | **77%** | **0%** |
| Mean proven ladder level (0–6) | 3.15 | **5.85** |
| Median time per repo | 26 s | 28 s |

The one repository RepoDoctor doesn't fix, `logic_bug`, is a genuine off-by-one in business logic. RepoDoctor reports it as an unresolved code defect instead of editing the test to make it pass. With the LLM planner turned on, it proposes a fix to the source code, and the tests verify that fix ([test](backend/tests/test_agent_e2e.py)). Full per-repository results are in [`benchmarks/results/latest.md`](benchmarks/results/latest.md). To reproduce them, run `repodoctor bench`.

### Real-repository audit

Fixture benchmarks only show that RepoDoctor fixes the breakages it was built for. To check whether its *errors* can be trusted, it was run on 17 real GitHub repositories (6 personal projects, 11 well-known tutorials and templates). Every diagnosis, repair and verdict was checked by hand against the code and logs. Before the audit, only 1 of 17 verdicts was fully correct: most of the reported errors were RepoDoctor's own, such as wrong package names, Poetry dependencies not read, PostgreSQL swapped for SQLite, and "verified" claims for apps that never ran. After fixing those causes, 16 of 17 verdicts are correct, there are no false success claims and no wrong edits, and missing machine prerequisites (a PostgreSQL server, libpq headers, Python 3.14) are reported as *environment, not the code*. Each mistake has a regression test named after its repository. The method, per-repository table and limits are in [docs/credibility-audit.md](docs/credibility-audit.md).

## The verification ladder

| # | Rung | Evidence required |
|---|---|---|
| 1 | Dependencies installed | one resolver pass over all manifests **and** `pip check` clean |
| 2 | Application imports | every project module and every third-party import loads (per-module timeout) |
| 3 | Application starts | the entrypoint boots and **answers HTTP** on its port, or stays alive / exits 0 |
| 4 | Database connects | the configured database is reachable **and** the schema is migrated (expected tables exist) |
| 5 | Tests pass | suite is green **and** no tests were lost (collected ≥ statically discovered) |
| 6 | Deploy config valid | Dockerfile `COPY`/`CMD` targets exist, compose contexts exist, frontend↔backend ports agree |

A rung that can't be evaluated because an earlier rung failed is reported as `SKIP`, never as a pass. A rung that doesn't apply (for example, no database) is `N/A`. "Verified" also needs evidence that something ran: at least one of import, start or tests must pass. A repository where only the install rung applied is reported as *not proven*, because that usually means RepoDoctor couldn't find the code, not that the code works.

## Architecture

```mermaid
flowchart LR
  A[analyze<br/>AST repo intelligence] --> P[provision<br/>Docker / venv sandbox]
  P --> V[verify<br/>6-rung ladder]
  V -- all green / budget --> C[clean room<br/>rebuild from patch,<br/>re-verify]
  V -- failing rung --> D[diagnose<br/>typed failure classifier]
  D --> PL[plan<br/>rules first → LLM fallback]
  PL -- nothing safe left --> C
  PL --> AP[apply<br/>policy-guarded executor<br/>git checkpoint]
  AP --> V
  C --> F[finalize<br/>patch · runbook · report]
```

The agent is a **LangGraph** state machine ([`agent/graph.py`](backend/repodoctor/agent/graph.py)).

| Component | What it does |
|---|---|
| **Repository intelligence** (`analysis/`) | Uses the Python AST, not regex, to find imports, `os.environ` reads (and whether they have defaults), app objects, entrypoints, `__tablename__`s and tests. Builds a module **dependency graph**. Maps import names to PyPI distributions (`yaml → PyYAML`). Detects SQL, Alembic or script-based migrations, deploy files and the frontend's API URLs. Finds a Python project kept in a subfolder (`backend/` next to `frontend/`), and runs its installs, imports, server, migrations and tests from there. Tells pytest tests apart from `test_*.py` files that are standalone scripts, which pytest would execute just by collecting them. |
| **Sandbox** (`sandbox/`) | Docker runs one container per run with `--cap-drop ALL`, `no-new-privileges`, memory, CPU and PID limits, and no host secrets. It can **switch the Python interpreter** when the repo pins one, or when a pinned package predates the current Python. The local virtualenv mode is for development and CI; it switches between the Pythons installed on the machine (`pythonX.Y` on PATH, or the `py` launcher on Windows). |
| **Diagnosis** (`diagnosis/`) | Ordered, deterministic rules turn logs into typed failures (`dependency_conflict`, `missing_env_var`, `db_schema_missing`, …), each carrying the log excerpt that triggered it. |
| **Repair** (`repair/`) | Every fix is a *declarative* action that gets policy-checked before it runs. **Tests, conftest and CI files are protected.** Commands go through an allowlist and paths can't escape the workspace. Actions are fingerprinted so the agent never retries an identical fix. Each iteration is a git checkpoint, and **any fix that lowers the proven level is rolled back automatically**. |
| **LLM planner** (`repair/llm.py`) | Only called for failures no rule can explain. It returns strict JSON actions and never touches files directly. If policy rejects a proposal, the rejection goes back to the model for one retry. Works with Anthropic or OpenAI-compatible APIs. |
| **Clean room** (`verify/cleanroom.py`) | Rebuilds the repository from only the files that would ship, replays the documented setup steps in a brand-new sandbox, and climbs the ladder again. Without this step, a `pip install` typed during debugging could make a repo look fixed when it isn't. |
| **Outputs** | A `git apply`-able `repodoctor.patch` (added dependencies pinned to the exact versions that passed verification), a reproducible `setup.sh` runbook, `report.md` and `report.json`. |
| **API + dashboard** | FastAPI with Server-Sent Events live streaming, PostgreSQL or SQLite persistence, a Redis job queue with horizontally scalable workers, and a React + TypeScript dashboard (live ladder, timeline, diff viewer, force-directed dependency graph, benchmark view). |

## Screenshots

| Live repair timeline | Repair iterations |
|---|---|
| ![](docs/screenshots/run-timeline.png) | ![](docs/screenshots/run-iterations.png) |
| **Minimal verified patch** | **Honest failure on a real code bug** |
| ![](docs/screenshots/patch.png) | ![](docs/screenshots/honest-failure.png) |

## Quick start

```bash
# 1. CLI (local venv sandbox, no Docker needed)
cd backend && pip install -e ".[dev]"
repodoctor fix multi_failure_service --sandbox local      # a benchmark fixture
repodoctor fix https://github.com/owner/repo              # any public repo
repodoctor scan ../benchmarks/fixtures/db_migration       # static profile only
repodoctor bench --workers 4                              # RepoDoctor vs naive agent
repodoctor bench --repos ../benchmarks/repos.example.txt  # ...on real GitHub repos

# 2. API + dashboard for development
repodoctor serve                                          # :8000
cd ../frontend && npm install && npm run dev              # :5173

# 3. Full stack: Docker sandboxes, Postgres, Redis, 2 workers
ANTHROPIC_API_KEY=... docker compose up --build           # http://localhost:8000
```

**Windows:** the commands above work in PowerShell as two separate lines (`cd backend`, then `pip install -e ".[dev]"`). Ideally use a virtual environment (`python -m venv .venv; .venv\Scripts\activate`). Native Windows support for the local sandbox is best-effort. **WSL2** or `docker compose` gives the most faithful Linux sandbox.

Setting `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY` with `REPODOCTOR_LLM_PROVIDER=openai`) turns on the LLM fallback. Everything else works without a key.

## Tests

```bash
cd backend
pytest -m "not e2e"   # 95 unit tests: analysis, classifier, rules, policy, API, real-repo layouts (~15 s)
pytest -m e2e         # 4 end-to-end agent runs, including a scripted LLM that first tries to cheat
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs ruff, both test tiers and the frontend build. You can also trigger the benchmark in Docker sandboxes from CI.

## Project layout

```
backend/repodoctor/
  analysis/      scanner.py (AST intelligence + graph), manifests.py, import_map.py
  sandbox/       docker_sandbox.py, local_sandbox.py
  verify/        ladder.py (6 rungs), probes.py (in-sandbox probes), cleanroom.py
  diagnosis/     classifier.py
  repair/        rules.py, actions.py (policy + executor), llm.py, patch.py
  agent/         graph.py (LangGraph), workspace.py
  eval/          baseline.py (naive agent), bench.py (metrics)
  api/           app.py (FastAPI + SSE), db.py (SQLAlchemy), worker.py (Redis queue)
benchmarks/fixtures/   13 broken repos + expected outcomes
frontend/              React + TypeScript dashboard (Vite)
```

## Limitations and next steps

- Python and Node are supported. Go, Rust and Java would need new manifest parsers and ladder probes.
- The Postgres and MySQL rung checks reachability and schema, but doesn't provision database containers yet (the next step is sidecar services from `docker-compose.yml`).
- The headline benchmark is synthetic but controlled. `repodoctor bench --repos FILE` runs both agents on real GitHub repositories (see below), so far on a sample of three; the next step is a larger sample and a comparison with published environment-setup benchmarks such as ResearchEnvBench (IJCAI 2026).

### Benchmarking real repositories

```bash
repodoctor bench --repos repos.txt --workers 4
```

`repos.txt` lists one repository per line as `<url> [ref]`. The ref is an optional tag, branch or full commit SHA; `owner/repo` and `.../tree/<ref>` URLs also work, and `#` starts a comment ([example](benchmarks/repos.example.txt)). Each repository is fetched once and pinned to a commit, and both agents start from that identical snapshot. The resolved commit is recorded so the run can be reproduced. If a repository can't be fetched or an agent crashes on it, that shows up as an error row and the other repositories still run. Results go to `benchmarks/results/real/` (change this with `--out`), so they never overwrite the fixture results. These are untrusted repositories, and the local sandbox runs their install scripts and tests directly on your machine, so prefer `--sandbox docker` for isolation. Docker sandboxes use the full `python:X.Y` images, which include a C compiler like a developer machine does (`REPODOCTOR_DOCKER_SLIM=1` switches to the smaller images), and trust the host's CA bundle, so they work behind TLS-inspecting proxies.

First results, on the three pinned repositories in [`repos.example.txt`](benchmarks/repos.example.txt) (local sandbox, Python 3.13; [full results](benchmarks/results/real/latest.md)). The Docker sandbox gives the same outcome for every repository:

| Repository | Naive agent | RepoDoctor |
|---|---|---|
| pallets/itsdangerous 2.2.0 | claimed success, **not runnable** (pinned `freezegun` 1.4.0 crashes on Python 3.13) | ✅ verified, by switching to Python 3.12; no file changes |
| pallets/markupsafe 3.0.2 | ✅ verified | ✅ verified, no file changes |
| python-humanize/humanize 4.11.0 | ✅ verified | ✅ verified, no file changes |

The first run verified none of them. The cause was RepoDoctor itself (it installed every requirements lock at once, couldn't build projects whose version comes from git tags, and mistook the repos' own test modules, type-checking-only imports and `setup.py` for runtime dependencies), and all of these are fixed.

---

## For your résumé

**RepoDoctor: Autonomous Repository Repair Agent** · Python, LangGraph, FastAPI, Docker, PostgreSQL, Redis, React/TypeScript

- Built an autonomous LLM agent (LangGraph state machine) that diagnoses and repairs broken repositories in Docker sandboxes: dependency conflicts, missing packages, env vars, DB migrations, Python version drift and Docker/config errors.
- Designed a 6-rung verification ladder (install → import → start → database → tests → deploy) with clean-room re-verification from the generated patch. On a 13-repo benchmark this cut **false "it works" claims from 77% to 0%** and raised **verified-runnable repos from 23% to 92%** compared with a naive agent baseline.
- Built AST-based repository analysis (import→package resolution, env-var and migration detection, module dependency graph) and a deterministic failure classifier with a policy-guarded LLM fallback (protected tests, command allowlist, git-checkpoint rollback on regression).
- Shipped a FastAPI + SSE backend with a Redis worker queue and PostgreSQL, a React/TypeScript dashboard with a live ladder, diff viewer and dependency graph, plus 99 pytest tests and GitHub Actions CI.

**Interview talking points:** why `pip install` succeeding isn't proof · reward hacking (an agent editing tests to go green) and how the policy and test-count guard stop it · why verification must happen in a clean room · rules-first versus LLM-first cost and reproducibility trade-offs · rollback on regression.

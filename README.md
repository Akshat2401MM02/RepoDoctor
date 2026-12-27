# RepoDoctor 🩺

[![CI](https://github.com/Akshat2401MM02/RepoDoctor/actions/workflows/ci.yml/badge.svg)](https://github.com/Akshat2401MM02/RepoDoctor/actions/workflows/ci.yml)

**An autonomous agent that makes broken GitHub repositories runnable, and proves it.**

Most "AI fixes your repo" tools announce success when `pip install` exits 0. RepoDoctor climbs a six-rung verification ladder, repairs what fails, and claims success only when every applicable rung passes again in a **clean-room rebuild** made from its own patch.

![Benchmark](docs/screenshots/benchmark.png)

[Quick start](#quick-start) · [Results](#results) · [How it works](#how-it-works) · [Benchmarking](#benchmarking-your-own-repositories) · [Development](#development) · [Limitations](#limitations)

## Quick start

You need Python 3.11+ and Git. Node.js is needed for JavaScript repositories and the dashboard.

```bash
cd backend
pip install -e ".[dev]"
repodoctor fix multi_failure_service --sandbox local   # a bundled broken repo
repodoctor fix https://github.com/owner/repo           # any public repo
```

Each run writes these files to `runs/<run-id>/`:

| File | Contents |
|---|---|
| `repodoctor.patch` | The fix, ready for `git apply`; added dependencies are pinned to the versions that passed |
| `setup.sh` | The steps to get the repository running |
| `report.md`, `report.json` | The verdict, the evidence for each rung, and anything unresolved |

Other commands:

```bash
repodoctor scan ../benchmarks/fixtures/db_migration    # static analysis only, runs nothing
repodoctor bench                                       # RepoDoctor vs the naive agent
repodoctor serve                                       # API on :8000
```

**Dashboard:** with `repodoctor serve` running, start `npm install && npm run dev` in `frontend/` and open http://localhost:5173. For the full stack (Docker sandboxes, PostgreSQL, Redis, two workers), run `docker compose up --build` and open http://localhost:8000.

> [!WARNING]
> The local sandbox isolates Python packages, not your machine: a repository's install scripts and tests run directly on it. Use `--sandbox docker` for code you don't trust.

**Windows:** the local sandbox works natively on a best-effort basis. WSL2 or Docker is closer to a real Linux environment.

### Configuration

Set these as environment variables. Docker Compose reads only the LLM settings from a `.env` file ([example](.env.example)) and always uses Docker sandboxes.

| Variable | Default | Purpose |
|---|---|---|
| `REPODOCTOR_SANDBOX` | `auto` | `docker`, `local`, or `auto` (Docker if available) |
| `REPODOCTOR_MAX_ITERATIONS` | `8` | Repair attempts before stopping |
| `ANTHROPIC_API_KEY` | – | Turns on the optional LLM fallback; `--no-llm` turns it off for one `fix` |
| `REPODOCTOR_LLM_PROVIDER` | `anthropic` | Use `openai` with `OPENAI_API_KEY`, and set `REPODOCTOR_LLM_MODEL` too |
| `REPODOCTOR_DOCKER_SLIM` | `0` | `1` uses smaller images without a C compiler |

## Results

**Controlled benchmark.** 13 small repositories: 11 with setup failures, one healthy control and one real code bug. The naive agent installs the requirements and declares success. Both end states are verified in a fresh sandbox.

| Metric | Naive agent | **RepoDoctor** |
|---|---|---|
| Verified runnable | 23% | **92%** |
| **False claims** (said "works", it doesn't) | 77% | **0%** |
| Mean proven ladder level (0–6) | 3.15 | **5.85** |
| Median time per repository | 10.5 s | 11.2 s |

The unfixed repository, `logic_bug`, has an off-by-one in its business logic. RepoDoctor reports the defect instead of editing the test to pass. [Per-repository results](benchmarks/results/latest.md) (the screenshot above is from an earlier run with the same outcomes but longer times)

**Real repositories.** Fixtures only cover failures RepoDoctor was built for, so it was also run on 17 real projects, with every verdict checked by hand against the code and logs. The first run got 1 of 17 fully right. After its own mistakes were fixed, the same 17 gave 16 correct verdicts, no false claims and no wrong edits. Because the fixes came from this sample, it is not an independent test. [Method, table and limits](docs/credibility-audit.md)

## How it works

### The verification ladder

| # | Rung | Evidence required |
|---|---|---|
| 1 | Dependencies installed | One resolver pass over all manifests, and `pip check` is clean |
| 2 | Application imports | Every project module and third-party import loads |
| 3 | Application starts | The entrypoint answers HTTP, stays alive or exits 0 |
| 4 | Database connects | The configured database is reachable and its schema is migrated |
| 5 | Tests pass | The suite is green and no tests were lost |
| 6 | Deploy config valid | Dockerfile and compose paths exist; frontend and backend ports agree |

A rung blocked by an earlier failure is `SKIP`, never a pass; one that doesn't apply is `N/A`. If nothing could be started or tested, the verdict says so. Missing machine prerequisites, such as a PostgreSQL server, are reported as environment problems, not code problems.

### The repair loop

```mermaid
flowchart LR
  A[analyze] --> P[provision<br/>sandbox]
  P --> V[verify<br/>6-rung ladder]
  V -- all green / budget spent --> C[clean room<br/>rebuild and re-verify]
  V -- failing rung --> D[diagnose]
  D --> PL[plan<br/>rules, then LLM]
  PL -- nothing safe left --> C
  PL --> AP[apply<br/>policy check + checkpoint]
  AP --> V
  C --> F[finalize<br/>patch and report]
```

The loop is a LangGraph state machine. The code is in [`backend/repodoctor/`](backend/repodoctor):

| Package | Role |
|---|---|
| `analysis/` | Reads the code with Python's AST: imports, environment variables, entrypoints, database use, tests and a module graph. Maps import names to packages (`yaml` → `PyYAML`). |
| `sandbox/` | Docker containers with dropped capabilities, resource limits and no host secrets, or a local virtualenv. Both can switch Python version when a repository needs an older one. |
| `verify/` | The ladder, its probes and the clean-room rebuild. |
| `diagnosis/` | Turns logs into typed failures, each with the log excerpt that triggered it. |
| `repair/` | Deterministic rules first, then the optional LLM for what they can't fix. |
| `agent/` | The state machine and workspace handling. |
| `eval/` | The naive baseline and the benchmark. |
| `api/` | FastAPI with live event streaming, SQLite or PostgreSQL storage, and an optional Redis queue. |

### Safeguards

- **Evidence is protected.** Repairs, including the LLM's, can't edit tests, `conftest.py` or CI files.
- **Actions are constrained.** Fixes are declarative, commands go through an allowlist, and paths can't leave the workspace.
- **Regressions are undone.** Each iteration is a git checkpoint, rolled back if the ladder result gets worse.
- **No faked databases.** A PostgreSQL, MySQL or MongoDB project is never switched to SQLite to get a pass.

## Screenshots

| Live repair timeline | Repair iterations |
|---|---|
| ![Live timeline of a repair run](docs/screenshots/run-timeline.png) | ![Diagnoses and fixes per iteration](docs/screenshots/run-iterations.png) |
| **Verified patch** | **Honest failure on a code bug** |
| ![Diff of the verified patch](docs/screenshots/patch.png) | ![Run reporting an unresolved code defect](docs/screenshots/honest-failure.png) |

## Benchmarking your own repositories

```bash
repodoctor bench --repos ../benchmarks/repos.example.txt --sandbox docker
```

The file lists one `<url> [ref]` per line ([example](benchmarks/repos.example.txt)). Each repository is pinned to a commit, and both agents start from the same snapshot. Results go to `benchmarks/results/real/` unless you pass `--out`. On the three example repositories, RepoDoctor verified 3 of 3; the naive agent verified 2 and made one false claim ([results](benchmarks/results/real/latest.md)).

## Development

```bash
cd backend
ruff check repodoctor tests
pytest -m "not e2e"   # fast unit tests
pytest -m e2e         # full agent runs, needs PyPI access
```

CI runs these plus the frontend build, and the unit tests on Windows too. The Docker benchmark can be started by hand from the Actions tab.

## Limitations

- Only Python and Node.js repositories are supported.
- Database servers are checked but not started. Running them from a repository's `docker-compose.yml` is the next step.
- The real-repository sample is small and needs fresh projects.
- The LLM fallback has only been tested with a scripted model, not a live one.

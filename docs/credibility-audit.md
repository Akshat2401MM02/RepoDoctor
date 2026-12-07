# Credibility audit: RepoDoctor on 17 real repositories

**Question:** when RepoDoctor reports an error, is the error in the repository, or is it RepoDoctor's?

Using RepoDoctor on real projects showed the same errors in almost every repository. That pattern means the
tool is wrong, not the repositories. So we ran RepoDoctor on 17 real GitHub repositories. We read every
diagnosis, every repair and every verdict against the repository's actual code and logs, and labelled each
one *real problem* or *RepoDoctor's mistake*. Then we fixed the mistakes and ran the same repositories again.

## Method

- **Corpus:** 17 public repositories, pinned to the commits audited
  ([`benchmarks/repos.audit.txt`](../benchmarks/repos.audit.txt)). They mix the author's own projects (6) with
  well-known tutorials and templates (11): Flask, FastAPI, Django, Streamlit, Poetry, uv workspaces,
  docker-compose stacks, PostgreSQL and SQLite apps, and an ML pipeline.
- **Setup:** `repodoctor fix <url> --sandbox local --no-llm` on Linux, Python 3.13 as default; 3.11 and 3.12 are
  also installed. No PostgreSQL server and no libpq headers are present: this is a deliberately ordinary
  developer machine, so RepoDoctor must tell "the code is broken" apart from "this machine lacks something".
- **Before / after:** the original code (commit before this audit) and the fixed code ran one after the other,
  one repository at a time, on the same machine. The code was frozen during each run.
- **Ground truth:** for each repository we read the failing logs and the source code. A verdict counts as
  correct only if three things hold. Every problem it names really exists. It names the real blocker. And it
  claims "verified runnable" only when something actually ran.

## Headline

| | Before | After |
|---|---|---|
| Verdicts fully correct (manual review) | **1 / 17** | **16 / 17** (the 17th is right but its explanation is incomplete) |
| False "verified runnable" claims | **4** (3 never ran anything, 1 swapped PostgreSQL for SQLite) | **0** |
| Repositories where RepoDoctor made a wrong edit (wrong package, unneeded dependency, database swap) | **8** | **0** |
| Repositories with invented Dockerfile/compose errors | **2** (one with 8 false COPY errors) | **0** |
| Verified runnable | 5 (4 of them over-claims) | **7** (each one started the app or passed its tests) |
| Problems correctly blamed on the machine, not the code | 0 | 7 |

The fixture benchmark is unchanged: RepoDoctor 92% verified, 0% false claims; naive baseline 23% verified, 77% false claims.

## Per repository

"Env" means a need this machine doesn't meet, such as a PostgreSQL server, libpq headers or Python 3.14.
RepoDoctor now reports these separately, as *not the code's fault*.

| Repository | Before (original RepoDoctor) | After | Real problems in the repository |
|---|---|---|---|
| ayushkumar9122006/Quizee | Not runnable. Tried a SQLite swap and added `cryptography` (already provided by `PyJWT[crypto]`), then rolled both back. Listed `cryptography` as undeclared | Imports proven; start and database need PostgreSQL (env); compose file invalid | `docker-compose.yml` line 94: `SEED_STUDENT_PASSWORD:${…}` has no space after the colon, so the YAML is invalid |
| ayushkumar9122006/PDF-GPT | Added `faiss`, an unrelated PyPI project (`faiss-cpu` is declared), so the install failed and the cause was reported as "unknown" | Switches to Python 3.11 with no file edits (pins predate 3.12/3.13), then shows the real import failures | Incomplete pinning: unpinned `huggingface_hub` breaks `sentence-transformers`; unpinned `pyarrow` needs NumPy 2 while `numpy==1.24.3` is pinned |
| ayushkumar9122006/campus-grid-backend | Added `starlette` (comes with fastapi); install "unknown" | Fixes the real packaging bug (`pyproject.toml` flat layout: setuptools refuses `migrations` + `campus_grid`); then needs a database (env) | Packaging bug (fixed); connects to the database at import time |
| ayushkumar9122006/streamline-chat-backend | Blocked at the database rung with "DATABASE_URL is not set" (wrong reason) | Start and tests pass; database needs PostgreSQL (env) | None found |
| ayushkumar9122006/ingestify-async-backend | **False claim**: "verified 6/6" after replacing PostgreSQL with SQLite | Everything but the database proven; needs PostgreSQL (env) | None found |
| ayushkumar9122006/Context-Compression-for-AI-Agents | **Over-claim**: "verified runnable" from install and import alone | "Verified importable, not run": nothing runnable exists to check | None found (a library-style project) |
| miguelgrinberg/microblog | Install failed, "unknown" | Python 3.12 (pins predate 3.13), entrypoint from `.flaskenv`, app starts: **verified** | None (needs Python ≤ 3.12) |
| fastapi/full-stack-fastapi-template | 14 problems, mostly false: Dockerfile COPY paths checked against the wrong build context | Needs Python ≥ 3.14 (env); Docker config validates | None found |
| nsidnev/fastapi-realworld-example-app | Added `bcrypt` and `sqlalchemy` (Poetry dependencies were not read); install "unknown" | Installs `poetry.lock` versions; switches to 3.11 for `asyncpg`; locked `psycopg2-binary` must then compile and needs libpq headers (env) | Old lock: no wheels for current Pythons. *Explanation incomplete: it should also say the locked pin predates Python 3.11* |
| gothinkster/flask-realworld-example-app | Added `factory` (wrong project; `factory-boy` is meant) and `python-slugify` (already declared); install "unknown" | `psycopg2` (source package) needs libpq headers (env); suggests `psycopg2-binary` | Depends on source `psycopg2` |
| wsvincent/djangox | Added `debug-toolbar` (wrong name); Django imports failed with no settings configured | `runserver` starts: **verified** | None found |
| streamlit/demo-uber-nyc-pickups | **Over-claim**: "verified" from imports; the app was never started | `streamlit run` starts: **verified** | None found |
| hackersandslackers/flask-blueprint-tutorial | **Over-claim**: "verified" from imports; the app factory was never found | Starts through `create_app()`: **verified** | None found |
| testdrivenio/fastapi-tdd-docker | Added `newspaper` (wrong; `newspaper3k` is declared), `nltk` and `starlette`; started `app.main:application` (a local variable); "no CMD" on a `postgres` base image | Uses `DATABASE_URL` from the repository's own CI; starts; database reachable; 11 test errors | Unpinned `aiosqlite` is incompatible with pinned `tortoise-orm==0.25.0` (`'Connection' object has no attribute 'start'`) |
| alirezamika/autoscraper | Verified (tests pass) | Verified (tests pass) | None |
| krishnaik06/mlproject | Added the missing `dill` (right), then failed on a bogus "Empty module name" import | **Verified**, with the `dill` fix | Real: `dill` used but not declared (fixed) |
| mjhea0/flaskr-tdd | Wrong start command; "DATABASE_URL is not set" (it has a default) | Starts, tests pass: **verified** | None found |

## What RepoDoctor got wrong, by cause

Each cause below is fixed and has a regression test named after the repository where it happened
([`backend/tests/test_credibility.py`](../backend/tests/test_credibility.py), 33 tests).

1. **Import name ≠ package name.** `faiss` comes from `faiss-cpu`, `factory` from `factory-boy`, `newspaper` from
   `newspaper3k`, `debug_toolbar` from `django-debug-toolbar`. Packages that come with another one were
   reported missing: `starlette` with fastapi, `cryptography` with `PyJWT[crypto]`, `google.*` namespace
   packages. *Fix:* provider tables (alternatives, extras, bundled packages, namespace packages). A static
   "undeclared import" no longer edits anything: manifests change only when an import actually fails.
2. **Poetry projects not read.** Their dependencies looked undeclared, so RepoDoctor added them again.
   *Fix:* read Poetry dependencies and groups, translate `^`/`~` ranges, and prefer `poetry.lock` versions.
3. **Old pins blamed on the code.** Pins with no wheel for Python 3.13 were reported as "unknown" or patched.
   *Fix:* detect wheel-build failures and pins that predate the interpreter, then switch to an installed older
   Python first, which needs no file edits. A missing system header (`pg_config.h`) is reported as the machine's
   gap, and is blamed only on the package whose build needed it.
4. **Databases faked.** A missing PostgreSQL server was "fixed" by pointing the app at SQLite. That is
   verifying a different program. *Fix:* removed. A PostgreSQL, MySQL or MongoDB project is never given SQLite;
   an unreachable server is reported as an environment need. Values the repository's own CI sets (e.g.
   `DATABASE_URL=sqlite://sqlite.db`) are used before any guess.
5. **"Verified" without running anything.** Import-only results were labelled runnable. *Fix:* the verdict says
   "verified importable, not run" unless the app started or tests passed. Entry points are now found for
   Streamlit, Django `manage.py`, app factories, `.flaskenv`, Procfile, and scripts inside packages.
6. **Dockerfile checks used the wrong context.** COPY paths were checked against the Dockerfile's folder, not
   the compose `context:`. A `postgres` base image was flagged for having no CMD. *Fix:* read build contexts
   from compose, and expect a CMD only on generic base images.
7. **Harness artefacts reported as repository bugs.** RepoDoctor's own pytest triggered `pip check`
   conflicts. Port 8765 collisions crashed the start probe. A committed `test.db` was dropped from the clean
   room. A FAISS folder (`VECTOR_DB_PATH`) was treated as a database server. *Fix:* each one handled.
8. **Settings not understood.** pydantic `BaseSettings` fields, Django `DJANGO_SETTINGS_MODULE`, and variables
   with defaults computed in code produced false "missing" reports. *Fix:* fields become env vars, Django is set
   up before imports, and computed defaults are "not checked" rather than failures.

## Limits

- Seventeen repositories is a sample, not a benchmark. The cases are typical Python web and ML projects.
  Fixing exactly what this audit exposed risks overfitting to it, so the fixes are general rules (tables,
  parsers, honesty rules), not per-repository special cases. The next audit should use fresh repositories.
- The ground truth is one reviewer reading logs and code. Every claim in the table can be checked by running
  `repodoctor fix <url>` at the pinned commit; the report shows the evidence lines for each unresolved problem.
- Repositories that need a database server only reach "needs PostgreSQL". Starting compose sidecars is the
  next step.

## Reproduce

```bash
cd backend
repodoctor bench --repos ../benchmarks/repos.audit.txt --out ../benchmarks/results/audit
# or one repository:
repodoctor fix https://github.com/miguelgrinberg/microblog --sandbox local
```

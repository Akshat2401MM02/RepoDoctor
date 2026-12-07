"""Probe scripts executed *inside* the sandbox. Each prints one JSON line
prefixed with MARKER so results survive arbitrary noise on stdout."""

MARKER = "@@REPODOCTOR@@"

IMPORT_PROBE = r'''
import importlib, json, os, signal, sys, traceback
MARKER = "@@REPODOCTOR@@"
sys.path.insert(0, os.getcwd())
if os.path.isdir("src"):
    sys.path.insert(0, os.path.join(os.getcwd(), "src"))
targets = json.load(open(sys.argv[1]))
results = []
if os.environ.get("DJANGO_SETTINGS_MODULE"):
    # Django models and forms only import after django.setup(), exactly as manage.py does before running anything.
    try:
        import django
        django.setup()
    except BaseException as exc:
        tb = traceback.format_exc().splitlines()
        results.append({"module": "django.setup", "kind": "project", "ok": False, "error_type": type(exc).__name__,
                        "error": str(exc)[:500], "traceback": "\n".join(tb[-12:])})
class Hang(Exception):
    pass
def _alarm(*_):
    raise Hang("import did not finish within 15s (blocking code at import time?)")
HAS_ALARM = hasattr(signal, "SIGALRM")  # POSIX only; on Windows the outer command timeout applies
if HAS_ALARM:
    signal.signal(signal.SIGALRM, _alarm)
for kind, mod in targets:
    if HAS_ALARM:
        signal.alarm(15)
    try:
        importlib.import_module(mod)
        results.append({"module": mod, "kind": kind, "ok": True})
    except BaseException as exc:
        tb = traceback.format_exc().splitlines()
        results.append({"module": mod, "kind": kind, "ok": False, "error_type": type(exc).__name__,
                        "error": str(exc)[:500], "traceback": "\n".join(tb[-12:])})
    finally:
        if HAS_ALARM:
            signal.alarm(0)
print(MARKER + json.dumps(results))
'''

START_PROBE = r'''
import json, os, subprocess, sys, time, urllib.request, urllib.error
MARKER = "@@REPODOCTOR@@"
cmd, wait_s, port = sys.argv[1], float(sys.argv[2]), (int(sys.argv[3]) if sys.argv[3] != "none" else None)
grace_s = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
env = dict(os.environ)
if port:
    env["PORT"] = str(port)
# Next to this probe (the workspace's .repodoctor/), not the working directory: the app may start from a subfolder.
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "start.log")
log = open(LOG_PATH, "w", encoding="utf-8")
WINDOWS = os.name == "nt"
kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
if port:
    # Something already answering on the port would make any HTTP reply look like this app's: refuse to guess.
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        print(MARKER + json.dumps({"alive": False, "exit_code": None, "http_status": None, "port_in_use": True,
                                   "waited_s": 0, "output": f"port {port} is already in use by another process"}))
        sys.exit(0)
    except OSError:
        pass
proc = subprocess.Popen(cmd, shell=True, stdout=log, stderr=subprocess.STDOUT, env=env, **kw)
http_status, started = None, time.time()
deadline = started + wait_s
# A server that is still alive but not answering yet gets the grace period: slow is not broken.
hard_deadline = deadline + (grace_s if port else 0.0)
while time.time() < hard_deadline:
    if proc.poll() is not None:
        break
    if port:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as r:
                http_status = r.status
        except urllib.error.HTTPError as e:
            http_status = e.code
        except Exception:
            pass
        if http_status:
            break
    time.sleep(0.25)
alive = proc.poll() is None
exit_code = proc.returncode
if alive:
    import signal
    try:
        if WINDOWS:  # kill the shell AND the server it started
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        proc.terminate()
    try:
        proc.wait(5)
    except Exception:
        proc.kill()
log.close()
out = open(LOG_PATH, encoding="utf-8", errors="replace").read()[-6000:]
print(MARKER + json.dumps({"alive": alive, "exit_code": exit_code, "http_status": http_status, "output": out,
                           "waited_s": round(time.time() - started, 1)}))
'''

DB_PROBE = r'''
import json, os, re, socket, sqlite3, sys
MARKER = "@@REPODOCTOR@@"
cfg = json.load(open(sys.argv[1]))
url = os.environ.get(cfg.get("url_env") or "", "") or cfg.get("default_url") or ""
res = {"url_source": "env" if os.environ.get(cfg.get("url_env") or "") else ("default" if url else None)}
expected = cfg.get("expected_tables", [])
def done(**kw):
    res.update(kw); print(MARKER + json.dumps(res)); sys.exit(0)
if not url:
    done(ok=False, error=f"no database URL: {cfg.get('url_env') or 'DATABASE_URL'} is not set")
safe = re.sub(r"//([^:/@]+):([^@]+)@", r"//\1:***@", url)
res["url"] = safe
if url.startswith("sqlite") or url.endswith((".db", ".sqlite", ".sqlite3")):
    # SQLAlchemy writes sqlite:///rel.db (three slashes); Tortoise ORM and databases write sqlite://rel.db.
    path = re.sub(r"^sqlite(\+\w+)?://(/)?", "", url).split("?")[0]
    if path in ("", ":memory:", "/:memory:"):
        done(ok=True, backend="sqlite", tables=[], note="in-memory database")
    try:
        con = sqlite3.connect(path)
        con.execute("SELECT 1")
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    except Exception as e:
        done(ok=False, backend="sqlite", error=f"{type(e).__name__}: {e}")
    missing = [t for t in expected if t not in tables]
    done(ok=not missing, backend="sqlite", tables=tables, missing_tables=missing,
         error=(f"schema not migrated: missing tables {missing}" if missing else None))
m = re.match(r"(\w+)(?:\+\w+)?://(?:[^@/]*@)?([^:/?]+)(?::(\d+))?", url)
if not m:
    done(ok=False, error=f"unrecognised database URL scheme: {safe}")
scheme, host, port = m.group(1), m.group(2), m.group(3)
port = int(port or {"postgresql": 5432, "postgres": 5432, "mysql": 3306, "mongodb": 27017, "redis": 6379}.get(scheme, 0))
try:
    socket.create_connection((host, port), timeout=3).close()
except Exception as e:
    done(ok=False, backend=scheme, error=f"cannot reach {host}:{port}: {e}")
ASYNC_DRIVERS = ("+asyncpg", "+aiosqlite", "+aiomysql", "+asyncmy", "+psycopg_async")
def query_tables(sqlalchemy):
    if not any(d in url.split("://", 1)[0] for d in ASYNC_DRIVERS):
        eng = sqlalchemy.create_engine(url)
        with eng.connect() as c:
            c.execute(sqlalchemy.text("SELECT 1"))
            return sqlalchemy.inspect(c).get_table_names()
    # An async driver (postgresql+asyncpg://, as FastAPI apps use) needs the async engine:
    # the sync one fails with MissingGreenlet before it ever reaches the server.
    import asyncio
    from sqlalchemy.ext.asyncio import create_async_engine
    async def run():
        eng = create_async_engine(url)
        try:
            async with eng.connect() as c:
                await c.execute(sqlalchemy.text("SELECT 1"))
                return await c.run_sync(lambda sc: sqlalchemy.inspect(sc).get_table_names())
        finally:
            await eng.dispose()
    return asyncio.run(run())
try:
    import sqlalchemy
except ImportError:
    done(ok=True, backend=scheme, note="TCP reachable (sqlalchemy unavailable for a query check)")
try:
    tables = query_tables(sqlalchemy)
except Exception as e:  # a missing driver (ModuleNotFoundError: asyncpg) is a failure, not "unavailable"
    done(ok=False, backend=scheme, error=f"{type(e).__name__}: {e}")
missing = [t for t in expected if t not in tables]
done(ok=not missing, backend=scheme, tables=tables, missing_tables=missing,
     error=(f"schema not migrated: missing tables {missing}" if missing else None))
'''

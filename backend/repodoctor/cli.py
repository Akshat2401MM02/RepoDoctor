"""Command line interface.

    repodoctor fix <git-url | path | fixture>   repair a repository and write a report
    repodoctor scan <path>                      print the static repository profile
    repodoctor bench [--fixtures a,b]           RepoDoctor vs naive baseline on the bundled fixtures
    repodoctor bench --repos repos.txt          ... on real GitHub repositories (one URL per line)
    repodoctor serve                            start the API (dashboard backend)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

C = {"g": "\033[32m", "r": "\033[31m", "y": "\033[33m", "b": "\033[34m", "d": "\033[2m", "B": "\033[1m", "x": "\033[0m"}
if not sys.stdout.isatty():
    C = {k: "" for k in C}
STATUS = {"pass": f"{C['g']}PASS{C['x']}", "fail": f"{C['r']}FAIL{C['x']}", "skip": f"{C['d']}SKIP{C['x']}", "n/a": f"{C['d']} N/A{C['x']}"}


def printer(event: str, data: dict) -> None:
    if event == "phase":
        print(f"{C['b']}▶ {data['phase']:<10}{C['x']} {data['message']}")
    elif event == "analysis":
        print(f"  {C['d']}{data['files']} files, {data['loc']} LOC, ecosystems={data['ecosystems']}, "
              f"undeclared={list(data['undeclared'])}, env={data['env_required']}, tests={data['tests']}{C['x']}")
    elif event == "check":
        room = " [clean-room]" if data.get("cleanroom") else ""
        print(f"    {STATUS[data['status']]}  {data['label']:<32} {C['d']}{data['summary'][:90]}{room}{C['x']}")
    elif event == "diagnosis":
        print(f"  {C['y']}🔎 {data['kind']}{C['x']}: {data['message']}")
    elif event == "action":
        mark = f"{C['g']}🔧" if data["applied"] else f"{C['r']}✗"
        print(f"  {mark} [{data['source']}] {data['title']}{C['x']}" + (f" ({data['error']})" if data["error"] else ""))
    elif event == "rollback":
        print(f"  {C['r']}↩ rolled back iteration {data['iteration']} (proven {data['from']} → {data['to']}){C['x']}")
    elif event == "reproducibility_gap":
        print(f"  {C['r']}⚠ clean-room rebuild differs: {data['loop']}  →  {data['cleanroom']}{C['x']}")
    elif event == "llm":
        print(f"  {C['b']}🤖 {data['note']}{C['x']}")
    elif event == "done":
        colour = C["g"] if data["verified"] else C["y"]
        print(f"\n{colour}{C['B']}{data['claim']}{C['x']}  ({data['duration_s']}s)")


def cmd_fix(args) -> int:
    from .agent.graph import RepoDoctorAgent

    agent = RepoDoctorAgent(args.repo, sandbox_mode=args.sandbox, max_iterations=args.max_iterations,
                            use_llm=not args.no_llm, emit=printer)
    report = agent.run()
    out = agent.ws.parent
    print(f"\nReport: {out / 'report.md'}\nPatch:  {out / 'repodoctor.patch'} ({len(report.changed_files)} files)")
    return 0 if report.verified_success else 1


def cmd_scan(args) -> int:
    from .analysis.scanner import scan_repository

    p = scan_repository(Path(args.repo))
    data = p.model_dump(mode="json")
    if not args.graph:
        data.pop("graph_nodes"), data.pop("graph_edges")
    print(json.dumps(data, indent=2))
    return 0


def cmd_bench(args) -> int:
    from .config import settings
    from .eval.bench import render_markdown, run_benchmark
    from .eval.realrepos import load_repos_file
    from .sandbox import docker_available

    names = args.fixtures.split(",") if args.fixtures else None
    repos = None
    if args.repos:
        try:
            repos = load_repos_file(Path(args.repos))
        except (OSError, ValueError) as exc:
            print(f"{C['r']}{exc}{C['x']}", file=sys.stderr)
            return 2
        mode = args.sandbox or settings.sandbox
        if mode == "local" or (mode == "auto" and not docker_available()):
            print(f"{C['y']}⚠ Running {len(repos)} untrusted repositories with the local sandbox: their install scripts "
                  f"and tests execute on this machine. Use --sandbox docker for isolation.{C['x']}")
        print(f"Benchmarking {len(repos)} repositories from {args.repos}")

    def progress(row: dict) -> None:
        if row.get("error"):
            print(f"  {row['fixture']:<28} {row['agent']:<11} {C['r']}error{C['x']}  {row['error'][:100]}")
            return
        ok = f"{C['g']}verified{C['x']}" if row["verified_success"] else f"{C['r']}not verified{C['x']}"
        claim = "claimed ✓" if row["claimed_success"] else "claimed ✗"
        print(f"  {row['fixture']:<28} {row['agent']:<11} {claim}  {ok}  proven {row['proven_level']}/6  {row['seconds']}s")

    out = Path(args.out) if args.out else None
    result = run_benchmark(names, sandbox=args.sandbox, use_llm=args.llm, workers=args.workers, progress=progress,
                           repos=repos, out_dir=out)
    print("\n" + render_markdown(result))
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    uvicorn.run("repodoctor.api.app:app", host=args.host, port=args.port, reload=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="repodoctor", description="Make repositories runnable - and prove it.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fix", help="repair a repository")
    f.add_argument("repo")
    f.add_argument("--sandbox", choices=["auto", "docker", "local"], default=None)
    f.add_argument("--max-iterations", type=int, default=None)
    f.add_argument("--no-llm", action="store_true", help="rule-based repairs only")
    f.set_defaults(func=cmd_fix)
    s = sub.add_parser("scan", help="static repository profile")
    s.add_argument("repo")
    s.add_argument("--graph", action="store_true")
    s.set_defaults(func=cmd_scan)
    b = sub.add_parser("bench", help="benchmark against the naive baseline")
    target = b.add_mutually_exclusive_group()
    target.add_argument("--fixtures", default=None, help="comma-separated fixture names (default: all)")
    target.add_argument("--repos", default=None, metavar="FILE",
                        help="file of real repository URLs, one per line: '<url> [ref]', '#' comments")
    b.add_argument("--out", default=None, metavar="DIR",
                   help="results directory (default: benchmarks/results, or benchmarks/results/real with --repos)")
    b.add_argument("--sandbox", choices=["auto", "docker", "local"], default=None)
    b.add_argument("--llm", action="store_true")
    b.add_argument("--workers", type=int, default=3)
    b.set_defaults(func=cmd_bench)
    v = sub.add_parser("serve", help="run the API server")
    v.add_argument("--host", default="0.0.0.0")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # show the cause, not a 60-line LangGraph traceback
        msg = str(exc)
        print(f"\n{C['r']}{C['B']}RepoDoctor stopped:{C['x']} {msg.splitlines()[0] if msg else type(exc).__name__}")
        detail = "\n".join(l for l in msg.splitlines()[1:] if "WARNING: Retrying" not in l)[-1500:]
        if detail.strip():
            print(f"{C['d']}{detail}{C['x']}")
        if "getaddrinfo" in msg or "Failed to resolve" in msg or "No matching distribution found for pytest" in msg:
            print(f"\n{C['y']}The sandbox could not reach PyPI. Check that `pip download pytest -d %TEMP%` works in this "
                  f"terminal; if you use a proxy, set HTTPS_PROXY before running repodoctor.{C['x']}")
        if os.getenv("REPODOCTOR_DEBUG"):
            raise
        return 2


if __name__ == "__main__":
    sys.exit(main())

"""Benchmark: RepoDoctor vs a naive agent on intentionally broken fixtures or real repositories.

Metrics
-------
* verified_success  all applicable ladder rungs pass in a clean-room rebuild
* claimed_success   what the agent *said* at the end
* false_claim       claimed_success and not verified_success  ← the "claim gap"
* proven_level      contiguous rungs proven (0-6), a graded alternative to pass/fail
"""
from __future__ import annotations

import json
import re
import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..agent.graph import RepoDoctorAgent
from ..config import BENCHMARK_FIXTURES, settings
from ..models import Report
from .baseline import run_baseline
from .realrepos import RepoSpec, checkout


def list_fixtures() -> list[dict]:
    out = []
    for d in sorted(BENCHMARK_FIXTURES.iterdir()):
        if d.is_dir():
            meta = {}
            if (d / "repodoctor.expect.json").exists():
                meta = json.loads((d / "repodoctor.expect.json").read_text(encoding="utf-8", errors="replace"))
            out.append({"name": d.name, **meta})
    return out


def _row(name: str, r: Report, seconds: float) -> dict:
    f = r.final_ladder
    return {
        "fixture": name, "agent": r.agent, "claimed_success": r.claimed_success,
        "verified_success": r.verified_success,
        "false_claim": r.claimed_success and not r.verified_success,
        "proven_level": f.proven_level if f else 0, "passed": f.passed if f else 0,
        "applicable": f.applicable if f else 0, "scoreline": f.scoreline() if f else "",
        "iterations": len(r.iterations), "llm_calls": r.llm_calls, "changed_files": r.changed_files,
        "reproducibility_gap": r.reproducibility_gap, "seconds": round(seconds, 1), "run_id": r.run_id,
        "unresolved": [d.kind.value for d in r.unresolved],
    }


def _error_row(name: str, agent: str, exc: Exception, seconds: float) -> dict:
    msg = str(exc).strip().splitlines()
    return {
        "fixture": name, "agent": agent, "claimed_success": False, "verified_success": False, "false_claim": False,
        "proven_level": 0, "passed": 0, "applicable": 0, "scoreline": "", "iterations": 0, "llm_calls": 0,
        "changed_files": [], "reproducibility_gap": False, "seconds": round(seconds, 1), "run_id": None,
        "unresolved": [], "error": f"{type(exc).__name__}: {msg[0] if msg else ''}"[:300],
    }


def run_one(name: str, sandbox: str | None, use_llm: bool, source: str | None = None,
            label: str | None = None) -> list[dict]:
    """Run both agents on one target. `source` is what they acquire (defaults to the fixture `name`).

    A crash in one agent becomes an error row instead of aborting the whole benchmark: on real
    repositories, an unexpected layout must not cost the results of every other repository.
    """
    source = source or name
    rows = []
    for agent, run in (("baseline", lambda: run_baseline(source, sandbox, label=label)),
                       ("repodoctor", lambda: RepoDoctorAgent(source, sandbox_mode=sandbox, use_llm=use_llm,
                                                              label=label).run())):
        t = time.monotonic()
        try:
            rows.append(_row(name, run(), time.monotonic() - t))
        except Exception as exc:
            rows.append(_error_row(name, agent, exc, time.monotonic() - t))
    return rows


def _run_real(spec: RepoSpec, src_root: Path, sandbox: str | None, use_llm: bool) -> tuple[dict, list[dict]]:
    meta = {"name": spec.slug, "url": spec.url, "ref": spec.ref, "commit": None}
    dest = src_root / re.sub(r"[^\w.-]+", "_", spec.slug)
    t = time.monotonic()
    try:
        meta["commit"] = checkout(spec.url, spec.ref, dest)
    except Exception as exc:
        meta["error"] = str(exc)[:300]
        return meta, [_error_row(spec.slug, a, exc, time.monotonic() - t) for a in ("baseline", "repodoctor")]
    label = f"{spec.url}@{meta['commit'][:12]}"
    return meta, run_one(spec.slug, sandbox, use_llm, source=str(dest), label=label)


def summarize(rows: list[dict], fixtures: list[dict]) -> dict:
    expect = {f["name"]: f for f in fixtures}
    summary = {}
    for agent in ("baseline", "repodoctor"):
        rs = [r for r in rows if r["agent"] == agent]
        if not rs:
            continue
        claims = [r for r in rs if r["claimed_success"]]
        summary[agent] = {
            "repos": len(rs),
            "verified_success_rate": round(sum(r["verified_success"] for r in rs) / len(rs), 3),
            "claim_rate": round(len(claims) / len(rs), 3),
            "false_claim_rate": round(sum(r["false_claim"] for r in claims) / len(claims), 3) if claims else 0.0,
            "mean_proven_level": round(statistics.mean(r["proven_level"] for r in rs), 2),
            "mean_rungs_passed": round(statistics.mean(r["passed"] for r in rs), 2),
            "median_seconds": round(statistics.median(r["seconds"] for r in rs), 1),
            "llm_calls": sum(r["llm_calls"] for r in rs),
            "errors": sum(1 for r in rs if r.get("error")),
        }
        if agent == "repodoctor":
            summary[agent]["matches_expectation"] = sum(
                1 for r in rs if expect.get(r["fixture"], {}).get("fixable_without_llm") in (None, r["verified_success"]))
    return summary


def run_benchmark(names: list[str] | None = None, sandbox: str | None = None, use_llm: bool = False,
                  workers: int = 3, out_dir: Path | None = None,
                  progress: Callable[[dict], None] | None = None, repos: list[RepoSpec] | None = None) -> dict:
    """Benchmark the bundled fixtures (default) or, with `repos`, real repositories.

    Real-repository results go to benchmarks/results/real/ by default, so they never overwrite the
    fixture results that the dashboard and README read from benchmarks/results/.
    """
    results_root = BENCHMARK_FIXTURES.parent / "results"
    rows: list[dict] = []

    def collect(result: list[dict]) -> None:
        rows.extend(result)
        for r in result:
            if progress:
                progress(r)

    if repos is not None:
        src_root = settings.runs_dir / "bench-src" / time.strftime("%Y%m%d-%H%M%S")
        fixtures = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for meta, result in pool.map(lambda s: _run_real(s, src_root, sandbox, use_llm), repos):
                fixtures.append(meta)
                collect(result)
        out_dir = out_dir or (results_root / "real")
    else:
        fixtures = [f for f in list_fixtures() if not names or f["name"] in names]
        if names and (missing := sorted(set(names) - {f["name"] for f in fixtures})):
            raise ValueError(f"unknown fixture(s): {', '.join(missing)}")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(lambda f: run_one(f["name"], sandbox, use_llm), fixtures):
                collect(result)
        out_dir = out_dir or results_root
    rows.sort(key=lambda r: (r["fixture"], r["agent"]))
    result = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "sandbox": sandbox or settings.sandbox,
              "llm": use_llm, "kind": "real" if repos is not None else "fixtures",
              "fixtures": fixtures, "rows": rows, "summary": summarize(rows, fixtures)}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "latest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out_dir / "latest.md").write_text(render_markdown(result), encoding="utf-8")
    return result


def render_markdown(result: dict) -> str:
    s = result["summary"]
    lines = ["# RepoDoctor benchmark", "", f"Generated {result['generated_at']} · sandbox: {result['sandbox']} · LLM: {result['llm']}", "",
             "| Metric | Naive baseline | RepoDoctor |", "|---|---|---|"]
    b, r = s.get("baseline", {}), s.get("repodoctor", {})
    for key, label, pct in [("verified_success_rate", "Verified runnable (clean room)", True),
                            ("claim_rate", "Claimed success", True),
                            ("false_claim_rate", "False claims (claimed ∧ ¬verified)", True),
                            ("mean_proven_level", "Mean proven ladder level (0-6)", False),
                            ("mean_rungs_passed", "Mean rungs passed", False),
                            ("median_seconds", "Median time (s)", False)]:
        fmt = (lambda v: f"{v * 100:.0f}%") if pct else (lambda v: f"{v}")
        lines.append(f"| {label} | {fmt(b.get(key, 0))} | {fmt(r.get(key, 0))} |")
    if any(v.get("errors") for v in (b, r)):
        lines.append(f"| Errors (agent crashed) | {b.get('errors', 0)} | {r.get('errors', 0)} |")
    real = result.get("kind") == "real"
    if real:
        lines += ["", "| Repository | Commit |", "|---|---|"]
        for f in result["fixtures"]:
            commit = f"`{f['commit'][:12]}`" if f.get("commit") else f"fetch failed: {f.get('error', '')}"
            lines.append(f"| [{f['name']}]({f['url']}) | {commit} |")
    lines += ["", f"| {'Repository' if real else 'Fixture'} | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |",
              "|---|---|---|---|---|---|---|---|"]
    for row in result["rows"]:
        if row.get("error"):
            lines.append(f"| {row['fixture']} | {row['agent']} | – | ❌ | – | error: {row['error']} | – | {row['seconds']}s |")
            continue
        lines.append(f"| {row['fixture']} | {row['agent']} | {'yes' if row['claimed_success'] else 'no'} | "
                     f"{'✅' if row['verified_success'] else '❌'} | {row['proven_level']}/6 | `{row['scoreline']}` | "
                     f"{row['iterations']} | {row['seconds']}s |")
    return "\n".join(lines) + "\n"

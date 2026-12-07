"""Human-readable repair report."""
from __future__ import annotations

from ..models import LADDER_ORDER, LEVEL_LABELS, LadderResult, Report, Status

ICON = {Status.PASS: "✅", Status.FAIL: "❌", Status.SKIP: "⏭️", Status.NA: "➖"}


def ladder_table(before: LadderResult | None, after: LadderResult | None) -> str:
    rows = ["| # | Rung | Before | After | Evidence |", "|---|---|---|---|---|"]
    for i, level in enumerate(LADDER_ORDER, 1):
        b = before.get(level) if before else None
        a = after.get(level) if after else None
        rows.append(f"| {i} | {LEVEL_LABELS[level]} | {ICON[b.status] if b else ''} {b.status.value if b else ''} | "
                    f"{ICON[a.status] if a else ''} {a.status.value if a else ''} | {(a.summary if a else '').replace('|', '/')} |")
    return "\n".join(rows)


def render_markdown(r: Report) -> str:
    p = r.profile
    out = [
        f"# RepoDoctor repair report: `{r.repo}`",
        "",
        f"**Verdict:** {'✅ VERIFIED RUNNABLE' if r.verified_success else '⚠️ NOT FULLY RUNNABLE'}  ",
        f"**Claim (evidence-backed):** {r.claim}  ",
        f"**Stopped because:** {r.stop_reason}  ",
        f"**Sandbox:** {r.sandbox} · **Iterations:** {len(r.iterations)} · **LLM calls:** {r.llm_calls} · "
        f"**Duration:** {r.duration_s:.1f}s",
        "",
        "## Verification ladder",
        "",
        ladder_table(r.initial_ladder, r.final_ladder),
        "",
    ]
    if p:
        out += [
            "## Repository intelligence",
            "",
            f"- Ecosystems: {', '.join(p.ecosystems) or 'unknown'} · {p.file_count} files · {p.loc} Python LOC",
            f"- Manifests: {', '.join(p.manifests) or 'none'}",
            f"- Third-party imports: {len(p.used_imports)} · declared dependencies: {len(p.declared_deps)}",
            f"- Undeclared imports found statically: {', '.join(f'{k}→{v}' for k, v in p.undeclared_imports.items()) or 'none'}"
            + (" (warning only: manifests are edited only when an import actually fails)" if p.undeclared_imports else ""),
            f"- Required env vars (no default): {', '.join(e.name for e in p.env_vars if e.required) or 'none'}",
            f"- Entrypoints: {', '.join(e['command'] for e in p.entrypoints) or 'none'}",
            f"- Database: {', '.join(p.database.drivers) or 'none'}"
            + (f" (migrations: {p.database.migration_tool})" if p.database.migration_tool else ""),
            f"- Tests discovered statically: {p.static_test_count}",
            f"- Module graph: {len(p.graph_nodes)} nodes, {len(p.graph_edges)} edges",
            "",
        ]
    if r.iterations:
        out += ["## Repair iterations", ""]
        for it in r.iterations:
            out.append(f"### Iteration {it.index}: failing at `{it.failing_level.value if it.failing_level else '-'}` "
                       f"(proven {it.proven_before} → {it.proven_after})")
            for d in it.diagnoses:
                out.append(f"- 🔎 **{d.kind.value}**: {d.message}")
            for o in it.outcomes:
                mark = "🔧" if o.applied else "↩️"
                out.append(f"- {mark} [{o.action.source}] **{o.action.title}**: {o.action.rationale}"
                           + (f" _(not applied: {o.error})_" if o.error else ""))
            out.append("")
    if r.unresolved:
        out += ["## Unresolved issues", ""]
        for d in r.unresolved:
            tag = " (environment, not the code)" if d.data.get("environment") else ""
            out.append(f"- **{d.kind.value}** at `{d.level.value}`{tag}: {d.message}")
            # The evidence, so the reader can check the verdict instead of trusting it.
            lines = [l for l in (d.evidence or "").splitlines()
                     if l.strip() and not l.lstrip().startswith(("[notice]", "WARNING: Running pip as"))]
            if lines and not d.evidence.startswith("static analysis"):
                out += ["", "  ```text", *(f"  {l}" for l in lines[-25:]), "  ```", ""]
        out.append("")
    if r.setup_commands:
        out += ["## Reproduce", "", "```bash", *r.setup_commands, "```", ""]
    if r.patch:
        out += [f"## Patch ({len(r.changed_files)} file(s): {', '.join(r.changed_files)})", "", "```diff", r.patch.strip(), "```", ""]
    return "\n".join(out)

import { useEffect, useMemo, useState } from "react";
import { api, Check, Level, RunDetail, StreamEvent, streamEvents } from "../api";
import { DepGraph } from "./DepGraph";
import { DiffView } from "./DiffView";
import { LadderView } from "./LadderView";

type Tab = "timeline" | "iterations" | "patch" | "graph" | "runbook" | "evidence";

function eventLine(e: StreamEvent): { icon: string; text: string; cls: string } | null {
  const d = e.data;
  switch (e.type) {
    case "phase": return { icon: "▸", text: `${d.phase}: ${d.message}`, cls: "ev-phase" };
    case "analysis": return { icon: "◎", text: `${d.files} files · ${d.loc} LOC · ${d.ecosystems.join("+")} · ${Object.keys(d.undeclared).length} undeclared imports · ${d.env_required.length} required env vars · ${d.tests} tests`, cls: "ev-info" };
    case "check": return { icon: d.status === "pass" ? "✓" : d.status === "fail" ? "✕" : "·", text: `${d.cleanroom ? "[clean room] " : ""}${d.label}: ${d.summary}`, cls: `ev-check ev-${d.status.replace("/", "")}` };
    case "diagnosis": return { icon: "⚑", text: `${d.kind} — ${d.message}`, cls: "ev-diag" };
    case "action": return { icon: d.applied ? "⚙" : "⤺", text: `[${d.source}] ${d.title}${d.error ? ` (${d.error})` : ""}`, cls: d.applied ? "ev-action" : "ev-fail" };
    case "rollback": return { icon: "⤺", text: `Rolled back iteration ${d.iteration}: proven level fell ${d.from} → ${d.to}`, cls: "ev-fail" };
    case "reproducibility_gap": return { icon: "!", text: `Clean-room rebuild differs from working sandbox`, cls: "ev-fail" };
    case "llm": return { icon: "✦", text: `LLM planner: ${d.note}`, cls: "ev-llm" };
    case "done": return { icon: d.verified ? "★" : "■", text: d.claim, cls: d.verified ? "ev-done" : "ev-partial" };
    case "error": return { icon: "✕", text: d.message, cls: "ev-fail" };
    default: return null;
  }
}

export function RunView({ id }: { id: string }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [tab, setTab] = useState<Tab>("timeline");

  useEffect(() => {
    setEvents([]);
    api.run(id).then(setRun);
    const stop = streamEvents(id, (e) => setEvents((xs) => (xs.some((x) => x.seq === e.seq) ? xs : [...xs, e])),
      () => api.run(id).then(setRun));
    return stop;
  }, [id]);

  const live = useMemo(() => {
    const before: Partial<Record<Level, Check>> = {}, now: Partial<Record<Level, Check>> = {};
    let firstRound = true;
    for (const e of events) {
      if (e.type === "phase" && e.data.phase === "apply") firstRound = false;
      if (e.type === "check") {
        if (firstRound && !e.data.cleanroom) before[e.data.level as Level] = e.data;
        now[e.data.level as Level] = e.data;
      }
    }
    return { before: Object.values(before) as Check[], now: Object.values(now) as Check[] };
  }, [events]);

  const report = run?.report;
  const done = !!report;
  const status = run?.status ?? "queued";

  return (
    <div className="page run">
      <header className="run-head">
        <div>
          <a href="#/" className="back">← runs</a>
          <h1>{run?.repo ?? "…"}</h1>
          <div className="meta">
            <span className={`pill pill-${status}`}>{status}</span>
            {report && <span>{report.sandbox}</span>}
            {report && <span>{report.iterations.length} iteration(s)</span>}
            {report && <span>{report.llm_calls} LLM call(s)</span>}
            {report?.finished_at && <span>{((+new Date(report.finished_at) - +new Date(report.started_at)) / 1000).toFixed(1)}s</span>}
          </div>
        </div>
        {report && (
          <div className={`verdict ${report.verified_success ? "ok" : "warn"}`}>
            <div className="verdict-k">{report.verified_success ? "VERIFIED RUNNABLE" : "NOT FULLY RUNNABLE"}</div>
            <div className="verdict-v">{report.claim}</div>
          </div>
        )}
      </header>

      <div className="run-grid">
        <aside>
          <h3>Verification ladder</h3>
          <LadderView before={report?.initial_ladder?.checks ?? live.before} after={report?.final_ladder?.checks ?? live.now} live={!done} />
          <div className="claim-box">
            <h4>Claim vs proof</h4>
            <p>The agent's verdict is computed from ladder evidence in a <b>fresh sandbox rebuilt from the patch alone</b>,
              never from its own judgement. Tests are protected files; a "green" suite with fewer tests than discovered fails.</p>
            {report?.loop_ladder && report.final_ladder && (
              <div className="claim-row">
                <span>Working sandbox: {report.loop_ladder.checks.filter((c) => c.status === "pass").length} pass</span>
                <span>Clean room: {report.final_ladder.checks.filter((c) => c.status === "pass").length} pass</span>
              </div>
            )}
          </div>
          {report?.unresolved?.length ? (
            <div className="unresolved">
              <h4>Unresolved</h4>
              {report.unresolved.map((d, i) => <div key={i} className="unres"><b>{d.kind}</b> at {d.level}: {d.message}</div>)}
            </div>
          ) : null}
        </aside>

        <main>
          <nav className="tabs">
            {(["timeline", "iterations", "patch", "graph", "runbook", "evidence"] as Tab[]).map((t) => (
              <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)} disabled={!done && t !== "timeline"}>
                {t}{t === "patch" && report ? ` (${report.changed_files.length})` : ""}
              </button>
            ))}
          </nav>

          {tab === "timeline" && (
            <div className="timeline">
              {events.map((e) => {
                const l = eventLine(e);
                return l && <div key={e.seq} className={`ev ${l.cls}`}><span className="ev-i">{l.icon}</span><span>{l.text}</span></div>;
              })}
              {!done && status !== "error" && <div className="ev ev-wait"><span className="spinner" /> working…</div>}
            </div>
          )}

          {tab === "iterations" && report && (
            <div className="iters">
              {!report.iterations.length && <div className="empty">No repairs were needed or possible.</div>}
              {report.iterations.map((it) => (
                <div key={it.index} className="iter">
                  <div className="iter-h">
                    <b>Iteration {it.index}</b>
                    <span>failing at <code>{it.failing_level}</code></span>
                    <span className="iter-delta">proven {it.proven_before} → {it.proven_after}</span>
                  </div>
                  {it.diagnoses.map((d, i) => (
                    <div key={i} className="diag">
                      <span className="tag">{d.kind}</span> {d.message}
                      {d.evidence && <details><summary>evidence</summary><pre>{d.evidence}</pre></details>}
                    </div>
                  ))}
                  {it.outcomes.map((o, i) => (
                    <div key={i} className={`fix ${o.applied ? "" : "fix-no"}`}>
                      <span className={`tag tag-${o.action.source}`}>{o.action.source}</span>
                      <b>{o.action.title}</b>
                      <p>{o.action.rationale}</p>
                      {o.error && <p className="err">{o.error}</p>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}

          {tab === "patch" && report && (
            <>
              <div className="toolbar">
                <a className="btn" href={`/api/runs/${id}/patch`} download={`repodoctor-${id}.patch`}>Download .patch</a>
                <a className="btn" href={`/api/runs/${id}/report.md`} target="_blank">Report (markdown)</a>
              </div>
              <DiffView patch={report.patch} />
            </>
          )}

          {tab === "graph" && report?.profile && (
            <DepGraph nodes={report.profile.graph_nodes} edges={report.profile.graph_edges}
                      undeclared={Object.keys(report.profile.undeclared_imports)} />
          )}

          {tab === "runbook" && report && (
            <pre className="runbook">{report.setup_commands.join("\n")}</pre>
          )}

          {tab === "evidence" && report?.final_ladder && (
            <div className="evidence">
              {report.final_ladder.checks.map((c) => (
                <details key={c.level} open={c.status === "fail"}>
                  <summary><span className={`dot dot-${c.status.replace("/", "")}`} /> {c.level} — {c.summary}</summary>
                  {c.command && <div className="cmd">$ {c.command} <span>exit {String(c.exit_code)} · {c.duration_s}s</span></div>}
                  {c.log_tail && <pre>{c.log_tail}</pre>}
                </details>
              ))}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

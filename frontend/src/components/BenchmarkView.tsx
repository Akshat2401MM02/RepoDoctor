import { useEffect, useState } from "react";
import { api, BenchKind, BenchResult, BenchRow } from "../api";

function pct(v?: number) { return v == null ? "–" : `${Math.round(v * 100)}%`; }

const KINDS: { id: BenchKind; label: string }[] = [
  { id: "fixtures", label: "Broken fixtures" },
  { id: "real", label: "Real repositories" },
];

function rowLabel(r?: BenchRow) {
  if (!r) return "";
  if (r.error) return "error";
  return r.false_claim ? "false claim" : r.verified_success ? "verified" : r.claimed_success ? "" : "honest: not claimed";
}

export function BenchmarkView() {
  const [kind, setKind] = useState<BenchKind>("fixtures");
  const [data, setData] = useState<{ running: boolean; progress: BenchRow[]; result: BenchResult | null } | null>(null);
  const load = () => api.bench(kind).then(setData).catch(() => {});
  useEffect(() => { setData(null); load(); const t = setInterval(load, 4000); return () => clearInterval(t); }, [kind]);
  const res = data?.result;
  const b = res?.summary.baseline, r = res?.summary.repodoctor;
  const names = res ? [...new Set(res.rows.map((x) => x.fixture))] : [];
  const row = (f: string, a: string) => res?.rows.find((x) => x.fixture === f && x.agent === a);
  const meta = (f: string) => res?.fixtures.find((x) => x.name === f);
  const real = kind === "real";

  return (
    <div className="page">
      <section className="bench-head">
        <div>
          <h1>Benchmark: claimed vs proven</h1>
          <p>A naive agent installs requirements and declares victory. RepoDoctor climbs the ladder. Both end states are
            re-verified independently in a clean-room sandbox. <b>False claim</b> = said it works, but it doesn't.</p>
        </div>
        {!real && (
          <button onClick={() => api.startBench().then(load)} disabled={data?.running}>
            {data?.running ? `Running… (${data.progress.length} done)` : "Re-run benchmark"}
          </button>
        )}
      </section>

      <div className="tabs">
        {KINDS.map((k) => (
          <button key={k.id} className={kind === k.id ? "on" : ""} onClick={() => setKind(k.id)}>{k.label}</button>
        ))}
      </div>

      {!res && (real
        ? <div className="empty">No real-repository results yet. Run <code>repodoctor bench --repos repos.txt</code> (one GitHub URL per line).</div>
        : <div className="empty">No benchmark results yet. Run <code>repodoctor bench</code> or press the button.</div>)}
      {res && (
        <>
          <div className="kpis">
            <div className="kpi"><span>Verified runnable</span><b>{pct(r?.verified_success_rate)}</b><i>baseline {pct(b?.verified_success_rate)}</i></div>
            <div className="kpi bad"><span>False claims</span><b>{pct(r?.false_claim_rate)}</b><i>baseline {pct(b?.false_claim_rate)}</i></div>
            <div className="kpi"><span>Mean proven level</span><b>{r?.mean_proven_level}/6</b><i>baseline {b?.mean_proven_level}/6</i></div>
            <div className="kpi"><span>Median time</span><b>{r?.median_seconds}s</b><i>baseline {b?.median_seconds}s</i></div>
          </div>

          <div className="bars">
            {names.map((f) => {
              const bb = row(f, "baseline"), rr = row(f, "repodoctor"), m = meta(f);
              return (
                <div key={f} className="bar-row">
                  <span className="bar-name" title={m?.error ?? rr?.error ?? bb?.error ?? m?.description}>
                    {real && m?.url ? <a href={m.url} target="_blank" rel="noreferrer">{f}</a> : f}
                    {real && (m?.commit ? <code className="commit">{m.commit.slice(0, 12)}</code> : <i className="fetch-failed"> fetch failed</i>)}
                  </span>
                  <div className="bar-pair">
                    <div className={`bar base ${bb?.false_claim ? "lie" : ""}`} style={{ width: `${((bb?.proven_level ?? 0) / 6) * 100}%` }}>
                      <span>{bb?.proven_level}/6 {rowLabel(bb) && `· ${rowLabel(bb)}`}</span>
                    </div>
                    <div className={`bar rd ${rr?.verified_success ? "ok" : ""}`} style={{ width: `${((rr?.proven_level ?? 0) / 6) * 100}%` }}>
                      <span>{rr?.proven_level}/6 {rowLabel(rr) && `· ${rowLabel(rr)}`}</span>
                    </div>
                  </div>
                </div>
              );
            })}
            <div className="legend"><span><i className="lg base" /> naive baseline</span><span><i className="lg rd" /> RepoDoctor</span><span><i className="lg lie" /> false claim</span></div>
          </div>
          <p className="foot">
            Generated {res.generated_at} · sandbox: {res.sandbox} · LLM: {String(res.llm)}
            {real && " · each repository pinned to the commit shown; both agents start from the same snapshot"}
          </p>
        </>
      )}
    </div>
  );
}

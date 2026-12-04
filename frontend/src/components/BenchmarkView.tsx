import { useEffect, useState } from "react";
import { api, BenchResult, BenchRow } from "../api";

function pct(v?: number) { return v == null ? "–" : `${Math.round(v * 100)}%`; }

export function BenchmarkView() {
  const [data, setData] = useState<{ running: boolean; progress: BenchRow[]; result: BenchResult | null } | null>(null);
  const load = () => api.bench().then(setData).catch(() => {});
  useEffect(() => { load(); const t = setInterval(load, 4000); return () => clearInterval(t); }, []);
  const res = data?.result;
  const b = res?.summary.baseline, r = res?.summary.repodoctor;
  const fixtures = res ? [...new Set(res.rows.map((x) => x.fixture))] : [];
  const row = (f: string, a: string) => res?.rows.find((x) => x.fixture === f && x.agent === a);

  return (
    <div className="page">
      <section className="bench-head">
        <div>
          <h1>Benchmark: claimed vs proven</h1>
          <p>A naive agent installs requirements and declares victory. RepoDoctor climbs the ladder. Both end states are
            re-verified independently in a clean-room sandbox. <b>False claim</b> = said it works, but it doesn't.</p>
        </div>
        <button onClick={() => api.startBench().then(load)} disabled={data?.running}>
          {data?.running ? `Running… (${data.progress.length} done)` : "Re-run benchmark"}
        </button>
      </section>

      {!res && <div className="empty">No benchmark results yet. Run <code>repodoctor bench</code> or press the button.</div>}
      {res && (
        <>
          <div className="kpis">
            <div className="kpi"><span>Verified runnable</span><b>{pct(r?.verified_success_rate)}</b><i>baseline {pct(b?.verified_success_rate)}</i></div>
            <div className="kpi bad"><span>False claims</span><b>{pct(r?.false_claim_rate)}</b><i>baseline {pct(b?.false_claim_rate)}</i></div>
            <div className="kpi"><span>Mean proven level</span><b>{r?.mean_proven_level}/6</b><i>baseline {b?.mean_proven_level}/6</i></div>
            <div className="kpi"><span>Median time</span><b>{r?.median_seconds}s</b><i>baseline {b?.median_seconds}s</i></div>
          </div>

          <div className="bars">
            {fixtures.map((f) => {
              const bb = row(f, "baseline"), rr = row(f, "repodoctor");
              return (
                <div key={f} className="bar-row">
                  <span className="bar-name">{f}</span>
                  <div className="bar-pair">
                    <div className={`bar base ${bb?.false_claim ? "lie" : ""}`} style={{ width: `${((bb?.proven_level ?? 0) / 6) * 100}%` }}>
                      <span>{bb?.proven_level}/6 {bb?.false_claim ? "· false claim" : bb?.verified_success ? "· verified" : ""}</span>
                    </div>
                    <div className={`bar rd ${rr?.verified_success ? "ok" : ""}`} style={{ width: `${((rr?.proven_level ?? 0) / 6) * 100}%` }}>
                      <span>{rr?.proven_level}/6 {rr?.verified_success ? "· verified" : rr?.claimed_success ? "" : "· honest: not claimed"}</span>
                    </div>
                  </div>
                </div>
              );
            })}
            <div className="legend"><span><i className="lg base" /> naive baseline</span><span><i className="lg rd" /> RepoDoctor</span><span><i className="lg lie" /> false claim</span></div>
          </div>
          <p className="foot">Generated {res.generated_at} · sandbox: {res.sandbox} · LLM: {String(res.llm)}</p>
        </>
      )}
    </div>
  );
}

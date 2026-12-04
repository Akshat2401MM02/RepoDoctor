import { useEffect, useState } from "react";
import { api, Fixture, RunSummary } from "../api";
import { MiniLadder } from "./LadderView";

export function RunsHome({ go }: { go: (path: string) => void }) {
  const [repo, setRepo] = useState("");
  const [useLlm, setUseLlm] = useState(true);
  const [fixtures, setFixtures] = useState<Fixture[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.fixtures().then(setFixtures).catch(() => {});
    const load = () => api.runs().then(setRuns).catch(() => {});
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);

  const start = async (target: string) => {
    setErr(null); setBusy(true);
    try {
      const { id } = await api.createRun(target.trim(), useLlm);
      go(`/runs/${id}`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="page">
      <section className="hero">
        <h1>Make it run. <em>Prove</em> it runs.</h1>
        <p>RepoDoctor clones a repository into a sandbox, diagnoses why it fails, repairs dependencies and configuration,
          and only claims success when a six-rung verification ladder passes in a clean-room rebuild.</p>
        <form className="submit" onSubmit={(e) => { e.preventDefault(); if (repo) start(repo); }}>
          <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/owner/repo  or a benchmark fixture name" />
          <label className="toggle"><input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} /> LLM fallback</label>
          <button disabled={busy || !repo}>{busy ? "Starting…" : "Diagnose & repair"}</button>
        </form>
        {err && <div className="error">{err}</div>}
      </section>

      <section>
        <h2>Benchmark fixtures <span className="sub">intentionally broken repos, one per failure class</span></h2>
        <div className="fixtures">
          {fixtures.map((f) => (
            <button key={f.name} className="fixture" onClick={() => start(f.name)} disabled={busy}>
              <span className="fx-cat">{f.category}</span>
              <span className="fx-name">{f.name}</span>
              <span className="fx-desc">{f.description}</span>
            </button>
          ))}
        </div>
      </section>

      <section>
        <h2>Recent runs</h2>
        {!runs.length && <div className="empty">No runs yet. Pick a fixture above to watch the agent work.</div>}
        <div className="runs">
          {runs.map((r) => (
            <a key={r.id} className="run-row" href={`#/runs/${r.id}`}>
              <span className={`pill pill-${r.status}`}>{r.status}</span>
              <span className="run-repo">{r.repo}</span>
              <MiniLadder level={r.proven_level} status={r.status} />
              <span className="run-claim">{r.claim ?? r.error ?? "…"}</span>
              <span className="run-time">{new Date(r.created_at).toLocaleTimeString()}</span>
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}

export type Status = "pass" | "fail" | "skip" | "n/a";
export type Level = "install" | "import" | "start" | "database" | "tests" | "deploy";

export const LEVELS: { id: Level; label: string; hint: string }[] = [
  { id: "install", label: "Dependencies installed", hint: "resolve + install, pip check clean" },
  { id: "import", label: "Application imports", hint: "every module & 3rd-party import loads" },
  { id: "start", label: "Application starts", hint: "entrypoint boots / answers HTTP" },
  { id: "database", label: "Database connects", hint: "reachable and schema migrated" },
  { id: "tests", label: "Tests pass", hint: "green, and no tests lost" },
  { id: "deploy", label: "Deploy config valid", hint: "Dockerfile, compose, cross-service ports" },
];

export interface Check {
  level: Level;
  status: Status;
  summary: string;
  command?: string | null;
  exit_code?: number | null;
  log_tail?: string;
  duration_s?: number;
  cleanroom?: boolean;
}
export interface Ladder { checks: Check[] }
export interface Diagnosis { kind: string; level: Level; message: string; subject?: string; evidence?: string; confidence: number }
export interface Action { kind: string; title: string; rationale: string; source: string; file_edits: any[]; commands: string[] }
export interface Outcome { action: Action; applied: boolean; error?: string | null }
export interface Iteration { index: number; failing_level: Level | null; diagnoses: Diagnosis[]; outcomes: Outcome[]; proven_before: number; proven_after: number }
export interface GraphNode { id: string; kind: string; file?: string | null }
export interface Profile {
  name: string; ecosystems: string[]; manifests: string[]; used_imports: string[]; undeclared_imports: Record<string, string>;
  env_vars: { name: string; required: boolean; files: string[] }[]; entrypoints: { command: string; kind: string }[];
  database: { detected: boolean; drivers: string[]; migration_tool?: string }; static_test_count: number;
  graph_nodes: GraphNode[]; graph_edges: { source: string; target: string }[]; file_count: number; loc: number;
  deploy_files: string[]; python_requires?: string | null;
}
export interface Report {
  run_id: string; repo: string; sandbox: string; claim: string; claimed_success: boolean; verified_success: boolean;
  stop_reason: string; initial_ladder?: Ladder; final_ladder?: Ladder; loop_ladder?: Ladder; iterations: Iteration[];
  patch: string; changed_files: string[]; setup_commands: string[]; unresolved: Diagnosis[]; profile?: Profile;
  llm_calls: number; started_at: string; finished_at?: string;
}
export interface RunSummary {
  id: string; repo: string; status: "queued" | "running" | "verified" | "partial" | "error";
  proven_level: number | null; claim: string | null; sandbox: string | null; error?: string | null;
  created_at: string; finished_at: string | null;
}
export interface RunDetail extends RunSummary { report: Report | null }
export interface Fixture {
  name: string; category?: string; description?: string; fixable_without_llm?: boolean;
  url?: string; ref?: string | null; commit?: string | null; error?: string;  // real repositories (bench --repos)
}
export interface BenchRow {
  fixture: string; agent: "baseline" | "repodoctor"; claimed_success: boolean; verified_success: boolean;
  false_claim: boolean; proven_level: number; passed: number; applicable: number; scoreline: string;
  iterations: number; seconds: number; llm_calls: number; changed_files: string[]; error?: string;
}
export type BenchKind = "fixtures" | "real";
export interface BenchResult {
  generated_at: string; sandbox: string; llm: boolean; rows: BenchRow[]; fixtures: Fixture[]; kind?: BenchKind;
  summary: Record<string, Record<string, number>>;
}

async function j<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? r.statusText);
  return r.json();
}

export const api = {
  health: () => j<any>("/api/health"),
  runs: () => j<RunSummary[]>("/api/runs"),
  run: (id: string) => j<RunDetail>(`/api/runs/${id}`),
  createRun: (repo: string, use_llm: boolean) =>
    j<{ id: string }>("/api/runs", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ repo, use_llm }) }),
  fixtures: () => j<Fixture[]>("/api/fixtures"),
  bench: (kind: BenchKind = "fixtures") =>
    j<{ running: boolean; progress: BenchRow[]; result: BenchResult | null }>(`/api/benchmarks/latest?kind=${kind}`),
  startBench: () => j<any>("/api/benchmarks", { method: "POST" }),
};

export interface StreamEvent { seq: number; type: string; data: any }

export function streamEvents(id: string, onEvent: (e: StreamEvent) => void, onEnd: () => void): () => void {
  const es = new EventSource(`/api/runs/${id}/events`);
  const types = ["phase", "analysis", "check", "ladder", "diagnosis", "plan", "action", "rollback", "llm", "reproducibility_gap", "done", "error"];
  for (const t of types) {
    es.addEventListener(t, (ev) => {
      const me = ev as MessageEvent;
      onEvent({ seq: Number(me.lastEventId), type: t, data: JSON.parse(me.data) });
    });
  }
  es.addEventListener("end", () => { es.close(); onEnd(); });
  es.onerror = () => { /* browser auto-reconnects with Last-Event-ID */ };
  return () => es.close();
}

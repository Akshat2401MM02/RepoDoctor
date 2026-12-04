import { Check, LEVELS, Level, Status } from "../api";

const GLYPH: Record<Status, string> = { pass: "✓", fail: "✕", skip: "–", "n/a": "·" };

export function StatusDot({ status }: { status?: Status }) {
  return <span className={`dot dot-${(status ?? "pending").replace("/", "")}`}>{status ? GLYPH[status] : ""}</span>;
}

export function MiniLadder({ level, status }: { level: number | null; status: string }) {
  return (
    <div className="mini-ladder" title={level == null ? "pending" : `proven ${level}/6`}>
      {LEVELS.map((l, i) => (
        <span key={l.id} className={`seg ${level == null ? "" : i < level ? "ok" : i === level && status !== "verified" ? "bad" : ""}`} />
      ))}
    </div>
  );
}

/** The verification ladder: before (initial) vs after (clean-room), rung by rung. */
export function LadderView({ before, after, live }: { before?: Check[]; after?: Check[]; live?: boolean }) {
  const find = (arr: Check[] | undefined, id: Level) => arr?.find((c) => c.level === id);
  return (
    <div className="ladder">
      <div className="ladder-head">
        <span>Rung</span>
        <span>Before</span>
        <span>{live ? "Now" : "Clean room"}</span>
      </div>
      {LEVELS.map((l, i) => {
        const b = find(before, l.id);
        const a = find(after, l.id);
        return (
          <div key={l.id} className={`rung rung-${(a?.status ?? "pending").replace("/", "")}`}>
            <div className="rung-label">
              <span className="rung-n">{i + 1}</span>
              <div>
                <div className="rung-title">{l.label}</div>
                <div className="rung-evidence">{a?.summary ?? l.hint}</div>
              </div>
            </div>
            <StatusDot status={b?.status} />
            <StatusDot status={a?.status} />
          </div>
        );
      })}
    </div>
  );
}

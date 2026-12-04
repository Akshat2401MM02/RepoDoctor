export function DiffView({ patch }: { patch: string }) {
  if (!patch.trim()) return <div className="empty">No files changed — the repository already verified as-is.</div>;
  const files = patch.split(/^diff --git /m).filter(Boolean);
  return (
    <div className="diff">
      {files.map((chunk, i) => {
        const lines = chunk.split("\n");
        const name = lines[0].split(" b/")[1] ?? lines[0];
        const adds = lines.filter((l) => l.startsWith("+") && !l.startsWith("+++")).length;
        const dels = lines.filter((l) => l.startsWith("-") && !l.startsWith("---")).length;
        return (
          <div className="diff-file" key={i}>
            <div className="diff-name">
              <span>{name}</span>
              <span><b className="add">+{adds}</b> <b className="del">−{dels}</b></span>
            </div>
            <pre>
              {lines.slice(1).filter((l) => !/^(index |new file|--- |\+\+\+ )/.test(l)).map((l, k) => (
                <div key={k} className={l.startsWith("+") ? "ln add" : l.startsWith("-") ? "ln del" : l.startsWith("@@") ? "ln hunk" : "ln"}>
                  {l || " "}
                </div>
              ))}
            </pre>
          </div>
        );
      })}
    </div>
  );
}

import { useEffect, useMemo, useState } from "react";
import { GraphNode } from "../api";

interface Props { nodes: GraphNode[]; edges: { source: string; target: string }[]; undeclared: string[] }
interface P { id: string; x: number; y: number; vx: number; vy: number; kind: string }

const W = 760, H = 460;

/** Small self-contained force layout (no d3) for the module dependency graph. */
export function DepGraph({ nodes, edges, undeclared }: Props) {
  const [hover, setHover] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const sim = useMemo(() => {
    const pts: P[] = nodes.map((n, i) => {
      const a = (i / Math.max(1, nodes.length)) * Math.PI * 2;
      return { id: n.id, kind: n.kind, x: W / 2 + Math.cos(a) * 160, y: H / 2 + Math.sin(a) * 140, vx: 0, vy: 0 };
    });
    const idx = new Map(pts.map((p, i) => [p.id, i]));
    const links = edges.map((e) => [idx.get(e.source)!, idx.get(e.target)!]).filter(([a, b]) => a != null && b != null);
    return { pts, links };
  }, [nodes, edges]);

  useEffect(() => {
    let frame = 0, raf = 0;
    const step = () => {
      const { pts, links } = sim;
      const alpha = Math.max(0.02, 1 - frame / 220);
      for (let i = 0; i < pts.length; i++)
        for (let j = i + 1; j < pts.length; j++) {
          const a = pts[i], b = pts[j];
          let dx = a.x - b.x, dy = a.y - b.y;
          const d2 = Math.max(dx * dx + dy * dy, 30);
          const f = (2600 / d2) * alpha;
          dx *= f / Math.sqrt(d2); dy *= f / Math.sqrt(d2);
          a.vx += dx; a.vy += dy; b.vx -= dx; b.vy -= dy;
        }
      for (const [s, t] of links) {
        const a = pts[s], b = pts[t];
        const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
        const f = ((d - 140) / d) * 0.04 * alpha;
        a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
      }
      for (const p of pts) {
        p.vx += (W / 2 - p.x) * 0.004 * alpha; p.vy += (H / 2 - p.y) * 0.004 * alpha;
        p.x = Math.min(W - 20, Math.max(20, p.x + p.vx)); p.y = Math.min(H - 20, Math.max(20, p.y + p.vy));
        p.vx *= 0.6; p.vy *= 0.6;
      }
      frame++;
      setTick(frame);
      if (frame < 260) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [sim]);

  if (!nodes.length) return <div className="empty">No Python modules to graph.</div>;
  const bad = new Set(undeclared.map((u) => `pkg:${u}`));
  const near = new Set<string>();
  if (hover) for (const e of edges) if (e.source === hover || e.target === hover) { near.add(e.source); near.add(e.target); }
  return (
    <div className="graph-wrap" data-tick={tick}>
      <svg viewBox={`0 0 ${W} ${H}`} className="graph">
        {sim.links.map(([s, t], i) => {
          const a = sim.pts[s], b = sim.pts[t];
          const on = hover && (a.id === hover || b.id === hover);
          return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} className={on ? "edge on" : "edge"} />;
        })}
        {sim.pts.map((p) => (
          <g key={p.id} transform={`translate(${p.x},${p.y})`} onMouseEnter={() => setHover(p.id)} onMouseLeave={() => setHover(null)}
             className={`gnode ${p.kind} ${bad.has(p.id) ? "undeclared" : ""} ${hover && !near.has(p.id) && hover !== p.id ? "dim" : ""}`}>
            <circle r={p.kind === "external" ? 7 : 9} />
            <text x={12} y={4}>{p.id.replace("pkg:", "")}</text>
          </g>
        ))}
      </svg>
      <div className="legend">
        <span><i className="lg local" /> project module</span>
        <span><i className="lg external" /> third-party package</span>
        <span><i className="lg undeclared" /> imported but undeclared</span>
      </div>
    </div>
  );
}

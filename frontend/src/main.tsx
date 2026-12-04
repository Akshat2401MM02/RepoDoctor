import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./api";
import { BenchmarkView } from "./components/BenchmarkView";
import { RunsHome } from "./components/RunsHome";
import { RunView } from "./components/RunView";
import "./styles.css";

function useHashRoute(): [string, (p: string) => void] {
  const [path, setPath] = useState(() => window.location.hash.slice(1) || "/");
  useEffect(() => {
    const on = () => setPath(window.location.hash.slice(1) || "/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return [path, (p) => { window.location.hash = p; }];
}

function App() {
  const [path, go] = useHashRoute();
  const [health, setHealth] = useState<any>(null);
  useEffect(() => { api.health().then(setHealth).catch(() => setHealth({ ok: false })); }, []);
  const runMatch = path.match(/^\/runs\/(\w+)/);
  return (
    <>
      <nav className="top">
        <a href="#/" className="brand"><span className="logo">+</span> RepoDoctor</a>
        <a href="#/" className={path === "/" ? "on" : ""}>Runs</a>
        <a href="#/benchmark" className={path === "/benchmark" ? "on" : ""}>Benchmark</a>
        <span className="grow" />
        {health && (
          <span className="health">
            <i className={health.ok ? "up" : "down"} /> {health.ok ? `sandbox: ${health.docker ? "docker" : health.sandbox}` : "API offline"}
            {health.ok && <> · LLM {health.llm ? "on" : "off"} · queue {health.queue}</>}
          </span>
        )}
      </nav>
      {runMatch ? <RunView key={runMatch[1]} id={runMatch[1]} /> : path === "/benchmark" ? <BenchmarkView /> : <RunsHome go={go} />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);

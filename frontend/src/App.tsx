import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ExpertiseSwitch } from "./expertise";
import type { Summary } from "./types";
import Dashboard from "./views/Dashboard";
import DesignSetup from "./views/DesignSetup";
import StageWorkspace from "./views/StageWorkspace";
import ToolLibrary from "./views/ToolLibrary";

type View =
  | { kind: "dashboard" }
  | { kind: "stage"; stage: string }
  | { kind: "tools" }
  | { kind: "design" };

export default function App() {
  const [view, setView] = useState<View>({ kind: "dashboard" });
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .summary()
      .then((s) => {
        setSummary(s);
        setError(null);
      })
      .catch((e) => setError(String(e.message ?? e)));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          Silicon<span>Forge</span>
        </div>
        {summary && (
          <div className="design-chip mono">
            {summary.design.name} · top: {summary.design.top}
          </div>
        )}
        <nav>
          <button
            className={view.kind === "dashboard" ? "nav-on" : ""}
            onClick={() => setView({ kind: "dashboard" })}
          >
            Flow
          </button>
          <button
            className={view.kind === "tools" ? "nav-on" : ""}
            onClick={() => setView({ kind: "tools" })}
          >
            Tool library
          </button>
          <button
            className={view.kind === "design" ? "nav-on" : ""}
            onClick={() => setView({ kind: "design" })}
          >
            Design setup
          </button>
        </nav>
        <div className="spacer" />
        <ExpertiseSwitch />
      </header>

      <main className="main">
        {error && (
          <div className="error-banner">
            Backend unreachable or project invalid: {error}
            <div className="dim">
              Start the server from your project directory: <code>sf serve</code>
            </div>
          </div>
        )}
        {view.kind === "dashboard" && (
          <Dashboard
            summary={summary}
            openStage={(stage) => setView({ kind: "stage", stage })}
            refresh={refresh}
          />
        )}
        {view.kind === "stage" && (
          <StageWorkspace
            stage={view.stage}
            back={() => {
              refresh();
              setView({ kind: "dashboard" });
            }}
          />
        )}
        {view.kind === "tools" && (
          <ToolLibrary openStage={(stage) => setView({ kind: "stage", stage })} />
        )}
        {view.kind === "design" && <DesignSetup onSaved={refresh} />}
      </main>
    </div>
  );
}

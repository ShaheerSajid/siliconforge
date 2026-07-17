// Stage workspace: Parameters · Mapping · Script · Results.
// Guided users land on Parameters; experts land on Mapping.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { FlowDef, RecipeDef, RunSummary, SlotValue, ToolSummary } from "../types";
import MappingTab from "./MappingTab";
import ParametersTab from "./ParametersTab";
import ResultsTab from "./ResultsTab";
import RunTab from "./RunTab";
import ScriptTab from "./ScriptTab";

type Tab = "parameters" | "mapping" | "script" | "run" | "results";

export default function StageWorkspace({ stage, back }: { stage: string; back: () => void }) {
  const { level } = useExpertise();
  const [flow, setFlow] = useState<FlowDef | null>(null);
  const [tools, setTools] = useState<ToolSummary[]>([]);
  const [recipes, setRecipes] = useState<RecipeDef[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [tool, setTool] = useState<string | null>(null);
  const [recipe, setRecipe] = useState<string | null>(null);
  const [overrides, setOverrides] = useState<Record<string, SlotValue>>({});
  const [tab, setTab] = useState<Tab>(level === "expert" ? "mapping" : "parameters");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refreshRuns = useCallback(() => {
    api.runs(stage).then(setRuns).catch(() => setRuns([]));
  }, [stage]);

  useEffect(() => {
    Promise.all([api.flow(stage), api.tools(), api.recipes(stage), api.summary()])
      .then(([f, t, r, s]) => {
        setFlow(f);
        setTools(t.filter((x) => x.stages.includes(stage)));
        setRecipes(r);
        const choice = s.stages.find((x) => x.stage === stage);
        setTool(choice?.tool ?? t.find((x) => x.stages.includes(stage))?.tool ?? null);
        setRecipe(choice?.recipe ?? null);
        setError(null);
      })
      .catch((e) => setError(String(e.message ?? e)));
    refreshRuns();
  }, [stage, refreshRuns]);

  const generate = async () => {
    setNotice(null);
    setError(null);
    try {
      const res = await api.generate({ stage, tool, recipe, overrides });
      setNotice(
        `Generated ${res.run_id}. Run the script in your EDA environment (${res.run_dir}/run.tcl), ` +
          `then ingest it from the Results tab.`,
      );
      refreshRuns();
      setTab("results");
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
    }
  };

  const toolName = useMemo(
    () => tools.find((t) => t.tool === tool)?.display_name ?? tool ?? "—",
    [tools, tool],
  );

  if (!flow) return <div className="dim">{error ?? "Loading stage…"}</div>;

  return (
    <div>
      <div className="ws-head">
        <button onClick={back}>← Flow</button>
        <h2>{flow.title ?? flow.stage}</h2>
        <span className="dim">
          tool:
          <select
            value={tool ?? ""}
            onChange={(e) => setTool(e.target.value)}
            style={{ marginLeft: 6 }}
          >
            {tools.map((t) => (
              <option key={t.tool} value={t.tool}>
                {t.display_name}
              </option>
            ))}
          </select>
        </span>
        <span className="dim">
          recipe:
          <select
            value={recipe ?? ""}
            onChange={(e) => setRecipe(e.target.value || null)}
            style={{ marginLeft: 6 }}
          >
            <option value="">(none)</option>
            {recipes.map((r) => (
              <option key={r.recipe} value={r.recipe} title={r.note ?? ""}>
                {r.recipe}
              </option>
            ))}
          </select>
        </span>
        <span className="grow" />
        <button className="primary" onClick={generate}>
          Generate run ▸
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="ok-banner">{notice}</div>}

      <div className="tabs">
        {(["parameters", "mapping", "script", "run", "results"] as Tab[]).map((t) => (
          <button key={t} className={tab === t ? "tab-on" : ""} onClick={() => setTab(t)}>
            {t[0].toUpperCase() + t.slice(1)}
          </button>
        ))}
      </div>

      {tab === "parameters" && (
        <ParametersTab
          flow={flow}
          recipes={recipes}
          recipe={recipe}
          overrides={overrides}
          setOverrides={setOverrides}
        />
      )}
      {tab === "mapping" && tool && (
        <MappingTab stage={stage} toolId={tool} flow={flow} onError={setError} />
      )}
      {tab === "script" && tool && (
        <ScriptTab
          stage={stage}
          tool={tool}
          toolName={toolName}
          tools={tools}
          recipe={recipe}
          overrides={overrides}
        />
      )}
      {tab === "run" && (
        <RunTab stage={stage} tool={tool} recipe={recipe} overrides={overrides} />
      )}
      {tab === "results" && (
        <ResultsTab stage={stage} flow={flow} runs={runs} refreshRuns={refreshRuns} />
      )}
    </div>
  );
}

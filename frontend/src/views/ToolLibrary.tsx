// Tool library: every tool the project can drive. A "tool" here is a data
// file — commands in, metric patterns out — so this is really a library view
// over tools/*.yaml (project) and SiliconForge's packaged defaults.

import { useEffect, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { ToolSummary } from "../types";

export default function ToolLibrary({ openStage }: { openStage: (stage: string) => void }) {
  const { level } = useExpertise();
  const [tools, setTools] = useState<ToolSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .tools()
      .then(setTools)
      .catch((e) => setError(String(e.message ?? e)));
  }, []);

  return (
    <div>
      <h2 className="page-title">Tool library</h2>
      {level === "guided" && (
        <div className="teach">
          <b>Why tools are files:</b> each card is one YAML file describing how a vendor tool
          expresses the flow's intents, plus how to read numbers out of its reports. Porting
          this methodology to a new tool means writing one such file — no code.
        </div>
      )}
      {error && <div className="error-banner">{error}</div>}

      <div className="tool-grid">
        {tools.map((t) => (
          <div className="card" key={t.tool}>
            <h3>{t.display_name}</h3>
            <dl className="kv">
              <dt>id</dt>
              <dd>{t.tool}</dd>
              <dt>vendor</dt>
              <dd>{t.vendor ?? "—"}</dd>
              <dt>stages</dt>
              <dd>{t.stages.join(", ") || "—"}</dd>
              <dt>metrics</dt>
              <dd>{t.metrics.join(", ") || "—"}</dd>
              {t.version_note && (
                <>
                  <dt>notes</dt>
                  <dd>{t.version_note}</dd>
                </>
              )}
              <dt>file</dt>
              <dd title="Edit this file directly — the GUI reloads from it">{t.source}</dd>
            </dl>
            <div className="row" style={{ marginTop: 10 }}>
              {t.stages.map((s) => (
                <button key={s} className="mini" onClick={() => openStage(s)}>
                  open {s} mapping
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h3>Add a tool</h3>
        <div className="dim">
          Create <code>tools/&lt;id&gt;.yaml</code> in your project (copy an existing tool file
          as a starting point) and it appears here automatically — project files shadow the
          packaged defaults. GUI-side tool authoring arrives with the next increment.
        </div>
      </div>
    </div>
  );
}

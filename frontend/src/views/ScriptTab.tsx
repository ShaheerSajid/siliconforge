// Script: the generated Tcl, live. Side-by-side mode shows the same intent
// rendered for two tools — the portability story on one screen.

import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { SlotValue, ToolSummary } from "../types";

function Pre({ script, other }: { script: string; other?: string | null }) {
  const otherLines = useMemo(() => new Set((other ?? "").split("\n")), [other]);
  return (
    <pre>
      {script.split("\n").map((line, i) => {
        const cls = line.trimStart().startsWith("#")
          ? "line-comment"
          : other && line.trim() !== "" && !otherLines.has(line)
            ? "line-diff"
            : "";
        return (
          <span key={i} className={cls}>
            {line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}

export default function ScriptTab({
  stage,
  tool,
  toolName,
  tools,
  recipe,
  overrides,
}: {
  stage: string;
  tool: string;
  toolName: string;
  tools: ToolSummary[];
  recipe: string | null;
  overrides: Record<string, SlotValue>;
}) {
  const { level } = useExpertise();
  const [script, setScript] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [compareTool, setCompareTool] = useState<string>("");
  const [compareScript, setCompareScript] = useState<string | null>(null);

  // Debounced: `overrides` is a fresh object on every keystroke in the params
  // tab — without the delay each character fires a POST /api/preview.
  useEffect(() => {
    const t = window.setTimeout(() => {
      api
        .preview({ stage, tool, recipe, overrides })
        .then((r) => {
          setScript(r.script);
          setError(null);
        })
        .catch((e) => setError(String(e.message ?? e)));
    }, 300);
    return () => window.clearTimeout(t);
  }, [stage, tool, recipe, overrides]);

  useEffect(() => {
    if (!compareTool) {
      setCompareScript(null);
      return;
    }
    const t = window.setTimeout(() => {
      api
        .preview({ stage, tool: compareTool, recipe, overrides })
        .then((r) => setCompareScript(r.script))
        .catch((e) => setCompareScript(`# preview failed: ${e.message ?? e}`));
    }, 300);
    return () => window.clearTimeout(t);
    // `tool` too: when the primary tool changes the diff baseline changes.
  }, [compareTool, stage, tool, recipe, overrides]);

  const download = () => {
    const blob = new Blob([script], { type: "text/plain" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${stage}_${tool}.tcl`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  if (error) return <div className="error-banner">{error}</div>;

  return (
    <div>
      {level === "guided" && (
        <div className="teach">
          <b>This is the real script.</b> Every parameter you set and every mapping command
          becomes a line here. Try “Compare with” to see the identical intent expressed in a
          different vendor's language — highlighted lines differ between the tools.
        </div>
      )}
      <div className="row" style={{ marginBottom: 10 }}>
        <span className="dim">Live preview — regenerated from the files on every change.</span>
        <span className="grow" />
        <label className="dim">
          Compare with:{" "}
          <select value={compareTool} onChange={(e) => setCompareTool(e.target.value)}>
            <option value="">(off)</option>
            {tools
              .filter((t) => t.tool !== tool)
              .map((t) => (
                <option key={t.tool} value={t.tool}>
                  {t.display_name}
                </option>
              ))}
          </select>
        </label>
        <button onClick={download}>Download .tcl</button>
      </div>

      <div className="script-pane">
        <div className="grow">
          <div className="pane-title">{toolName}</div>
          <Pre script={script} other={compareScript} />
        </div>
        {compareScript !== null && (
          <div className="grow">
            <div className="pane-title">
              {tools.find((t) => t.tool === compareTool)?.display_name ?? compareTool}
            </div>
            <Pre script={compareScript} other={script} />
          </div>
        )}
      </div>
    </div>
  );
}

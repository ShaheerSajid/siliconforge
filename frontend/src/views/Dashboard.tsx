// Flow dashboard: the stage pipeline with gate-driven status lights.

import { Fragment, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { PipelineStageResult, StageStatus, Summary } from "../types";

// Canonical RTL-to-GDS pipeline. Stages that have a flow (from the API) render
// as real cards; the rest show as greyed "planned" cards — no double-listing.
const FULL_PIPELINE = ["synthesis", "floorplan", "place", "cts", "route", "signoff"];

function statusClass(s: StageStatus): string {
  if (!s.configured) return "status-idle";
  if (!s.latest_run) return "status-idle";
  if (!s.latest_run.ingested) return "status-awaiting";
  switch (s.latest_run.status) {
    case "pass":
      return "status-pass";
    case "warn":
      return "status-warn";
    case "stop":
      return "status-stop";
    case "incomplete":
      return "status-incomplete";
    default:
      return "status-idle";
  }
}

function statusText(s: StageStatus): string {
  if (!s.configured) return "not configured";
  if (!s.latest_run) return "no runs yet";
  if (!s.latest_run.ingested) return "awaiting reports";
  // "incomplete" = a gate metric wasn't readable — nothing failed. Neutral label.
  if (s.latest_run.status === "incomplete") return "no data";
  return s.latest_run.status ?? "unknown";
}

export default function Dashboard({
  summary,
  openStage,
  refresh,
}: {
  summary: Summary | null;
  openStage: (stage: string) => void;
  refresh: () => void;
}) {
  const { level } = useExpertise();
  const [pipe, setPipe] = useState<PipelineStageResult[] | null>(null);
  const [piperun, setPiperun] = useState(false);
  const [pipeErr, setPipeErr] = useState<string | null>(null);
  if (!summary) return <div className="dim">Loading project…</div>;

  const runPipeline = async () => {
    setPiperun(true);
    setPipeErr(null);
    try {
      const d = await api.pipeline({ backend: "local" });
      setPipe(d.stages);
      refresh();
    } catch (e: unknown) {
      setPipeErr(String((e as Error).message ?? e));
    } finally {
      setPiperun(false);
    }
  };

  const latest = summary.stages
    .map((s) => s.latest_run)
    .filter((r) => r !== null)
    .sort((a, b) => (a!.created < b!.created ? 1 : -1))[0];

  const implementedNames = new Set(summary.stages.map((s) => s.stage));
  const plannedNames = FULL_PIPELINE.filter((n) => !implementedNames.has(n));
  const cards: Array<{ kind: "real"; s: StageStatus } | { kind: "planned"; name: string }> = [
    ...summary.stages.map((s) => ({ kind: "real" as const, s })),
    ...plannedNames.map((name) => ({ kind: "planned" as const, name })),
  ];

  return (
    <div>
      <h2 className="page-title">RTL → GDS flow</h2>
      {level === "guided" && (
        <div className="teach">
          <b>How this works:</b> each card is one stage of turning RTL into a chip. Click a
          stage to set its parameters, preview the exact tool script, and check results
          against the guardrails an expert set up. Grey stages are coming in later
          SiliconForge increments.
        </div>
      )}

      <div className="pipeline">
        {cards.map((c, i) => (
          <Fragment key={c.kind === "real" ? c.s.stage : c.name}>
            {c.kind === "real" ? (
              <div
                className="stage-card"
                onClick={() => openStage(c.s.stage)}
                title={c.s.title ?? c.s.stage}
              >
                <span className={`status-dot ${statusClass(c.s)}`} />
                <h3>{c.s.stage}</h3>
                <div className="tool">{c.s.tool ?? "—"}</div>
                <div className="dim" style={{ fontSize: 11.5 }}>
                  {statusText(c.s)}
                </div>
              </div>
            ) : (
              <div className="stage-card unconfigured" title="Planned in a later increment">
                <span className="status-dot status-idle" />
                <h3>{c.name}</h3>
                <div className="tool">—</div>
                <div className="dim" style={{ fontSize: 11.5 }}>
                  planned
                </div>
              </div>
            )}
            {i < cards.length - 1 && <div className="pipe-arrow">→</div>}
          </Fragment>
        ))}
      </div>

      <div className="card">
        <div className="row">
          <button className="primary" onClick={runPipeline} disabled={piperun}>
            {piperun ? "Running pipeline…" : "Run pipeline (Local) ▸"}
          </button>
          <span className="dim">
            Runs configured stages in order, auto-ingesting and halting at the first stop-gate.
          </span>
        </div>
        {pipeErr && (
          <div className="error-banner" style={{ marginTop: 10 }}>
            {pipeErr}
          </div>
        )}
        {pipe && (
          <div style={{ marginTop: 10 }}>
            {pipe.map((r) => (
              <div className="gate-row" key={r.stage}>
                <span
                  className={`status-dot status-${
                    r.gate_status ?? (r.exec_status === "succeeded" ? "idle" : "stop")
                  }`}
                />
                <span className="mono">{r.stage}</span>
                <span className="dim">exec {r.exec_status}</span>
                <span className="dim">gate {r.gate_status ?? "—"}</span>
                <span className="grow" />
                {r.halt && <span style={{ color: "var(--stop)" }}>HALT: {r.halt}</span>}
              </div>
            ))}
          </div>
        )}
      </div>

      {latest && (
        <div className="card">
          <h3>Latest run</h3>
          <div className="row">
            <span className="mono">{latest.run_id}</span>
            <span className="dim">{new Date(latest.created).toLocaleString()}</span>
            {latest.status && <span className={`status-dot status-${latest.status}`} />}
            <span>{latest.ingested ? latest.status : "awaiting reports"}</span>
            <span className="grow" />
            <button onClick={() => openStage(latest.stage)}>Open {latest.stage}</button>
          </div>
          {Object.values(latest.metrics).some((v) => v !== null) && (
            <div className="row" style={{ marginTop: 8 }}>
              {/* Only metrics that actually parsed — no rows of "= n/a" chips. */}
              {Object.entries(latest.metrics)
                .filter(([, v]) => v !== null)
                .map(([k, v]) => (
                  <span key={k} className="arg-chip">
                    {k} = {v}
                  </span>
                ))}
            </div>
          )}
          {latest.suggestions.map((s, i) => (
            <div key={i} className="suggest">
              <b>Suggested next move:</b> {s}
            </div>
          ))}
        </div>
      )}

      <div className="card">
        <h3>Project</h3>
        <dl className="kv">
          <dt>Directory</dt>
          <dd>{summary.project_dir}</dd>
          <dt>RTL</dt>
          <dd>{summary.design.rtl_files.join(", ") || "—"}</dd>
          <dt>Constraints</dt>
          <dd>{summary.design.sdc_files.join(", ") || "—"}</dd>
        </dl>
        <div className="row" style={{ marginTop: 10 }}>
          <button onClick={refresh}>Refresh from files</button>
          <span className="dim">
            Files are the source of truth — edits made in a text editor appear here.
          </span>
        </div>
      </div>
    </div>
  );
}

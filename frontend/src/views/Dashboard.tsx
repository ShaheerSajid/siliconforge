// Flow dashboard: the stage pipeline with gate-driven status lights.

import { Fragment } from "react";
import { useExpertise } from "../expertise";
import type { StageStatus, Summary } from "../types";

const PLANNED_STAGES = ["floorplan", "place", "cts", "route", "signoff"];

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
  if (!summary) return <div className="dim">Loading project…</div>;

  const latest = summary.stages
    .map((s) => s.latest_run)
    .filter((r) => r !== null)
    .sort((a, b) => (a!.created < b!.created ? 1 : -1))[0];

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
        {summary.stages.map((s) => (
          <Fragment key={s.stage}>
            <div
              className="stage-card"
              onClick={() => openStage(s.stage)}
              title={s.title ?? s.stage}
            >
              <span className={`status-dot ${statusClass(s)}`} />
              <h3>{s.stage}</h3>
              <div className="tool">{s.tool ?? "—"}</div>
              <div className="dim" style={{ fontSize: 11.5 }}>
                {statusText(s)}
              </div>
            </div>
            <div className="pipe-arrow">→</div>
          </Fragment>
        ))}
        {PLANNED_STAGES.map((name, i) => (
          <Fragment key={name}>
            <div className="stage-card unconfigured" title="Planned in a later increment">
              <span className="status-dot status-idle" />
              <h3>{name}</h3>
              <div className="tool">—</div>
              <div className="dim" style={{ fontSize: 11.5 }}>
                planned
              </div>
            </div>
            {i < PLANNED_STAGES.length - 1 && <div className="pipe-arrow">→</div>}
          </Fragment>
        ))}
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
          {Object.entries(latest.metrics).length > 0 && (
            <div className="row" style={{ marginTop: 8 }}>
              {Object.entries(latest.metrics).map(([k, v]) => (
                <span key={k} className="arg-chip">
                  {k} = {v ?? "n/a"}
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

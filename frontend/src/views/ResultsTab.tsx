// Results: runs of this stage — ingest reports, read the gates, follow the
// expert's decision rules. This is the metric-gated closure loop on screen.

import { useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { FlowDef, IngestResult, RunSummary } from "../types";

function gateColor(passed: boolean | null, onFail: string): string {
  if (passed === null) return "var(--idle)";
  if (passed) return "var(--pass)";
  return onFail === "stop" ? "var(--stop)" : "var(--warn)";
}

export default function ResultsTab({
  stage,
  flow,
  runs,
  refreshRuns,
}: {
  stage: string;
  flow: FlowDef;
  runs: RunSummary[];
  refreshRuns: () => void;
}) {
  const { level } = useExpertise();
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<IngestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const open = async (runId: string) => {
    setSelected(runId);
    setDetail(null);
    try {
      const d = await api.runDetail(stage, runId);
      setDetail(d.result);
      setError(null);
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
    }
  };

  const ingest = async (runId: string) => {
    setBusy(true);
    try {
      const result = await api.ingest(stage, runId);
      setSelected(runId);
      setDetail(result);
      setError(null);
      refreshRuns();
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {level === "guided" && (
        <div className="teach">
          <b>The loop:</b> Generate creates a run folder with the script. You execute that
          script in the EDA tool (ask your lead how your team launches it). When the reports
          exist, press <b>Ingest</b> — SiliconForge reads the numbers and checks them against
          the guardrails an expert defined, and tells you what to try next if something's off.
        </div>
      )}
      {error && <div className="error-banner">{error}</div>}

      <div className="card">
        <h3>Runs</h3>
        {runs.length === 0 && (
          <div className="dim">No runs yet — press “Generate run” (top right).</div>
        )}
        {runs.map((r) => (
          <div className="gate-row" key={r.run_id}>
            <span
              className={`status-dot status-${r.ingested ? (r.status ?? "idle") : "awaiting"}`}
            />
            <button
              style={{ border: "none", background: "none", fontFamily: "var(--mono)" }}
              onClick={() => open(r.run_id)}
            >
              {r.run_id}
            </button>
            <span className="dim">{new Date(r.created).toLocaleString()}</span>
            <span className="dim">
              {Object.entries(r.params)
                .map(([k, v]) => `${k}=${v}`)
                .join(" · ")}
            </span>
            <span className="grow" />
            {r.ingested ? (
              <span className="dim">{r.status}</span>
            ) : (
              <span className="dim">awaiting reports</span>
            )}
            <button className="mini" disabled={busy} onClick={() => ingest(r.run_id)}>
              {r.ingested ? "Re-ingest" : "Ingest reports"}
            </button>
          </div>
        ))}
      </div>

      {selected && detail && (
        <>
          <div className="card">
            <h3>
              Metrics — {selected} <span className={`status-dot status-${detail.status}`} />
            </h3>
            <table className="metric-table">
              <thead>
                <tr>
                  <th>canonical metric</th>
                  <th>value</th>
                </tr>
              </thead>
              <tbody>
                {/* Null metrics are unparsed/inapplicable noise — show values only. */}
                {Object.entries(detail.metrics)
                  .filter(([, v]) => v !== null)
                  .map(([k, v]) => (
                    <tr key={k}>
                      <td className="mono">{k}</td>
                      <td className="num">{v}</td>
                    </tr>
                  ))}
                {Object.values(detail.metrics).every((v) => v === null) && (
                  <tr>
                    <td className="dim" colSpan={2}>
                      No metrics parsed from this run's reports.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            {detail.missing_reports.length > 0 && (
              <div className="dim" style={{ marginTop: 8 }}>
                Reports this stage declared but did not produce:{" "}
                {detail.missing_reports.join(", ")}
              </div>
            )}
          </div>

          <div className="card">
            <h3>Gates</h3>
            {detail.gates.map((g) => (
              <div className="gate-row" key={g.id}>
                <span
                  className="gate-light"
                  style={{ background: gateColor(g.passed, g.on_fail) }}
                />
                <span className="mono">{g.id}</span>
                <span className="dim mono">
                  {g.metric} {g.check}
                </span>
                <span className="num mono">{g.value ?? "no data"}</span>
                <span className="grow" />
                {g.message && <span className="dim">{g.message}</span>}
              </div>
            ))}
            {detail.gates.length === 0 && (
              <div className="dim">This flow defines no gates yet.</div>
            )}
          </div>

          {detail.suggestions.length > 0 && (
            <div className="card">
              <h3>What the methodology suggests</h3>
              {detail.suggestions.map((s, i) => (
                <div key={i} className="suggest">
                  <b>Try:</b> {s}
                </div>
              ))}
            </div>
          )}

          {level === "guided" && (detail.status === "warn" || detail.status === "stop") && (
            <div className="teach">
              <b>Reading this:</b> amber gates are warnings you should understand before
              moving on; red gates block the next stage. The suggestions above were written
              by whoever authored this flow — they're the “what would the senior engineer
              do” answers. ({flow.knowledge.decisions.length} decision rule
              {flow.knowledge.decisions.length === 1 ? "" : "s"} are watching these metrics.)
            </div>
          )}
          {level === "guided" && detail.status === "incomplete" && (
            <div className="teach">
              <b>Reading this:</b> “incomplete” means a gate's metric could not be read —
              a report is missing or its number didn't parse. Nothing failed; check the
              missing-reports line above, or re-run the stage if the tool stopped early.
            </div>
          )}
        </>
      )}
    </div>
  );
}

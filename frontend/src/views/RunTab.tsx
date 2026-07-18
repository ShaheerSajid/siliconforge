// Run tab: launch a stage (Local/LSF), watch it live, and read the gates.
// The metric-gated closure loop, on screen.

import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useExpertise } from "../expertise";
import type { ExecState, IngestResult, SlotValue } from "../types";

function statusColor(s: string): string {
  switch (s) {
    case "succeeded":
      return "var(--pass)";
    case "failed":
      return "var(--stop)";
    case "running":
    case "submitted":
      return "var(--accent)";
    default:
      return "var(--idle)";
  }
}

function gateColor(passed: boolean | null, onFail: string): string {
  if (passed === null) return "var(--idle)";
  if (passed) return "var(--pass)";
  return onFail === "stop" ? "var(--stop)" : "var(--warn)";
}

export default function RunTab({
  stage,
  tool,
  recipe,
  overrides,
}: {
  stage: string;
  tool: string | null;
  recipe: string | null;
  overrides: Record<string, SlotValue>;
}) {
  const { level } = useExpertise();
  const [backend, setBackend] = useState("local");
  const [runId, setRunId] = useState<string | null>(null);
  const [exec, setExec] = useState<ExecState | null>(null);
  const [result, setResult] = useState<IngestResult | null>(null);
  const [log, setLog] = useState("");
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const terminal = exec?.status === "succeeded" || exec?.status === "failed";

  useEffect(() => {
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, []);

  const poll = (id: string) => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = window.setInterval(async () => {
      try {
        const ex = await api.runExec(stage, id);
        setExec(ex.exec);
        if (ex.result) setResult(ex.result);
        if (ex.ingest_error) setError(`run succeeded but ingest failed: ${ex.ingest_error}`);
        // Only pull the log when it can have content: while the tool runs, and
        // once on completion. A queued LSF job has nothing to read yet.
        const done = ex.exec.status === "succeeded" || ex.exec.status === "failed";
        if (ex.exec.status === "running" || done) {
          const l = await api.runLog(stage, id, 400);
          setLog(l.log);
        }
        if (done && timer.current) window.clearInterval(timer.current);
      } catch (e: unknown) {
        setError(String((e as Error).message ?? e));
        if (timer.current) window.clearInterval(timer.current);
      }
    }, 1500);
  };

  const run = async () => {
    setError(null);
    setResult(null);
    setLog("");
    setExec(null);
    try {
      const res = await api.execute({ stage, tool, recipe, overrides, backend });
      setRunId(res.run_id);
      setExec(res.exec);
      poll(res.run_id);
    } catch (e: unknown) {
      setError(String((e as Error).message ?? e));
    }
  };

  return (
    <div>
      {level === "guided" && (
        <div className="teach">
          <b>Run it for real.</b> Pick a backend and press Run — SiliconForge launches the
          tool, streams the log, and when it finishes reads the reports against the expert's
          gates. On <b>Local</b> it runs on this machine; <b>LSF</b> submits to your compute
          farm.
        </div>
      )}

      <div className="row" style={{ marginBottom: 12 }}>
        <label className="dim">
          Backend:{" "}
          <select value={backend} onChange={(e) => setBackend(e.target.value)} disabled={!terminal && !!exec}>
            <option value="local">Local</option>
            <option value="docker">Docker (container)</option>
            <option value="lsf">LSF (bsub)</option>
          </select>
        </label>
        <button className="primary" onClick={run} disabled={!!exec && !terminal}>
          {!exec || terminal ? "Run stage ▸" : "Running…"}
        </button>
        {exec && (
          <span className="row" style={{ gap: 8 }}>
            <span className="status-dot" style={{ background: statusColor(exec.status) }} />
            <span className="mono">{exec.status}</span>
            {exec.job_id && <span className="dim">job {exec.job_id}</span>}
            {exec.exit_code !== null && <span className="dim">exit {exec.exit_code}</span>}
            {exec.host && <span className="dim">on {exec.host}</span>}
          </span>
        )}
        <span className="grow" />
        {runId && <span className="dim mono">{runId}</span>}
      </div>

      {error && <div className="error-banner">{error}</div>}

      {result && (
        <div className="card">
          <h3>
            Gates <span className={`status-dot status-${result.status}`} />
            <span className="dim" style={{ marginLeft: 8 }}>
              {result.status === "incomplete" ? "incomplete — a gate metric could not be read" : result.status}
            </span>
          </h3>
          {result.status === "incomplete" && result.missing_reports.length > 0 && (
            <div className="dim" style={{ marginBottom: 6 }}>
              Reports declared but not produced: {result.missing_reports.join(", ")}
            </div>
          )}
          {result.gates.map((g) => (
            <div className="gate-row" key={g.id}>
              <span className="gate-light" style={{ background: gateColor(g.passed, g.on_fail) }} />
              <span className="mono">{g.id}</span>
              <span className="dim mono">
                {g.metric} {g.check}
              </span>
              <span className="num mono">{g.value ?? "no data"}</span>
              <span className="grow" />
              {g.message && <span className="dim">{g.message}</span>}
            </div>
          ))}
          {result.suggestions.map((s, i) => (
            <div key={i} className="suggest">
              <b>Try:</b> {s}
            </div>
          ))}
        </div>
      )}

      <div className="card">
        <h3>Log</h3>
        <pre
          className="mono"
          style={{
            background: "var(--bg-inset)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            padding: "10px 12px",
            maxHeight: "44vh",
            overflow: "auto",
            margin: 0,
            whiteSpace: "pre-wrap",
          }}
        >
          {log || (exec ? "(waiting for output…)" : "Press Run to launch this stage.")}
        </pre>
      </div>
    </div>
  );
}

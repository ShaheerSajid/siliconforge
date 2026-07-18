// Thin typed client over the SiliconForge API.

import type {
  DesignDoc,
  ExecuteResponse,
  FlowDef,
  IngestResult,
  PipelineStageResult,
  PreviewResponse,
  RecipeDef,
  RunExecResponse,
  RunSummary,
  SlotValue,
  Summary,
  TechDef,
  TechResponse,
  ToolDef,
  ToolSummary,
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  summary: () => request<Summary>("/api/summary"),
  design: () => request<DesignDoc>("/api/design"),
  saveDesign: (doc: DesignDoc) =>
    request<{ saved: string }>("/api/design", { method: "PUT", body: JSON.stringify(doc) }),
  tech: () => request<TechResponse>("/api/tech"),
  saveTech: (def: TechDef) =>
    request<{ saved: string }>("/api/tech", { method: "PUT", body: JSON.stringify(def) }),
  flows: () => request<FlowDef[]>("/api/flows"),
  flow: (stage: string) => request<FlowDef>(`/api/flows/${stage}`),
  tools: () => request<ToolSummary[]>("/api/tools"),
  tool: (id: string) => request<ToolDef>(`/api/tools/${id}`),
  saveTool: (id: string, def: ToolDef) =>
    request<{ saved: string }>(`/api/tools/${id}`, {
      method: "PUT",
      body: JSON.stringify(def),
    }),
  recipes: (stage?: string) =>
    request<RecipeDef[]>(`/api/recipes${stage ? `?stage=${stage}` : ""}`),
  preview: (body: {
    stage: string;
    tool?: string | null;
    recipe?: string | null;
    overrides?: Record<string, SlotValue>;
  }) => request<PreviewResponse>("/api/preview", { method: "POST", body: JSON.stringify(body) }),
  generate: (body: {
    stage: string;
    tool?: string | null;
    recipe?: string | null;
    overrides?: Record<string, SlotValue>;
  }) =>
    request<{ run_id: string; run_dir: string; script: string }>("/api/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  runs: (stage?: string) => request<RunSummary[]>(`/api/runs${stage ? `?stage=${stage}` : ""}`),
  ingest: (stage: string, run_id: string) =>
    request<IngestResult>("/api/runs/ingest", {
      method: "POST",
      body: JSON.stringify({ stage, run_id }),
    }),
  runDetail: (stage: string, runId: string) =>
    request<{ manifest: Record<string, unknown>; script: string | null; result: IngestResult | null }>(
      `/api/runs/${stage}/${runId}`,
    ),
  validate: () => request<{ level: string; where: string; message: string }[]>("/api/validate"),
  execute: (body: {
    stage: string;
    tool?: string | null;
    recipe?: string | null;
    overrides?: Record<string, SlotValue>;
    backend: string;
  }) => request<ExecuteResponse>("/api/runs/execute", { method: "POST", body: JSON.stringify(body) }),
  runExec: (stage: string, runId: string) =>
    request<RunExecResponse>(`/api/runs/${stage}/${runId}/exec`),
  runLog: (stage: string, runId: string, tail?: number) =>
    request<{ log: string }>(`/api/runs/${stage}/${runId}/log${tail ? `?tail=${tail}` : ""}`),
  pipeline: (body: { from_stage?: string | null; to_stage?: string | null; backend: string }) =>
    request<{ stages: PipelineStageResult[] }>("/api/pipeline", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

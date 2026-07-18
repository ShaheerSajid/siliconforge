// API payload types — mirror the pydantic models on the backend.

export type SlotValue = string | number | boolean | string[] | null;

export interface CommandSpec {
  id?: string | null;
  cmd: string;
  args: (string | number)[];
  enabled: boolean;
  when?: string | null;
  foreach?: string | null;
  note?: string | null;
}

export interface RawBlock {
  before?: string | null;
  after?: string | null;
  lines: string[];
}

export interface StageMapping {
  groups: Record<string, CommandSpec[]>;
  raw: RawBlock[];
}

export interface MetricSpec {
  from: string;
  pattern: string;
  unit?: string | null;
  scale: number;
}

export interface LaunchSpec {
  executable: string;
  args: string[];
  batch: boolean;
  success_exit_codes: number[];
  error_patterns: string[];
}

export interface ToolDef {
  tool: string;
  display_name: string;
  vendor?: string | null;
  language: string;
  version_note?: string | null;
  extends?: string | null;
  formatting: { list_style: string; path_style: string };
  script: { prologue: string[]; epilogue: string[] };
  launch?: LaunchSpec | null;
  stages: Record<string, StageMapping>;
  metrics: Record<string, MetricSpec>;
}

export interface ToolSummary {
  tool: string;
  display_name: string;
  vendor?: string | null;
  language: string;
  version_note?: string | null;
  stages: string[];
  metrics: string[];
  source: string;
}

export type Level = "guided" | "standard" | "expert";

export interface ParamSpec {
  type: "string" | "int" | "float" | "bool" | "enum" | "list";
  values?: string[] | null;
  default: SlotValue;
  required: boolean;
  level: Level;
  doc?: string | null;
}

export interface GateSpec {
  id: string;
  metric: string;
  check: string;
  on_fail: "warn" | "stop";
  message?: string | null;
}

export interface DecisionSpec {
  when: string;
  suggest: string;
  tags: string[];
}

export interface FlowDef {
  stage: string;
  title?: string | null;
  order: number;
  group_order: string[];
  group_docs: Record<string, string>;
  inputs: Record<string, { from: string; required: boolean }>;
  params: Record<string, ParamSpec>;
  reports: Record<string, { slot: string; default: string }>;
  outputs: Record<string, { slot: string; default: string }>;
  knowledge: {
    rationale: Record<string, string>;
    gates: GateSpec[];
    decisions: DecisionSpec[];
  };
}

export interface RecipeDef {
  recipe: string;
  stage: string;
  note?: string | null;
  params: Record<string, SlotValue>;
}

export interface RunSummary {
  run_id: string;
  stage: string;
  tool: string;
  created: string;
  params: Record<string, SlotValue>;
  path: string;
  ingested: boolean;
  status: string | null;
  metrics: Record<string, number | null>;
  suggestions: string[];
  exec_status: string | null;
  backend: string | null;
}

export type ExecStatus = "generated" | "submitted" | "running" | "succeeded" | "failed";

export interface ExecState {
  backend: string;
  status: ExecStatus;
  command: string;
  job_id: string | null;
  host: string | null;
  submitted_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  exit_code: number | null;
  log: string;
}

export interface ExecuteResponse {
  run_id: string;
  run_dir: string;
  stage: string;
  exec: ExecState;
}

export interface RunExecResponse {
  exec: ExecState;
  result: IngestResult | null;
  ingest_error?: string | null; // run succeeded but its reports failed to parse
}

// ------------------------- design.yaml / tech.yaml ------------------------- //
export interface LibraryCorner {
  name: string;
  search_paths: string[];
  timing_libs: string[];
  lef_files: string[];
  tech_lef?: string | null;
  qrc_tech?: string | null;
  ndm_ref_libs: string[];
  tech_file?: string | null;
  tluplus_max?: string | null;
  tluplus_min?: string | null;
  tluplus_map?: string | null;
}

export interface DesignDoc {
  design: {
    name: string;
    top: string;
    rtl_language: string;
    rtl_files: string[];
    include_dirs: string[];
    defines: Record<string, string>;
    sdc_files: string[];
    upf_files: string[];
  };
  tech?: string | null; // path to a tech/<pdk>/tech.yaml bundle
  vars: Record<string, string>;
  libraries: LibraryCorner[];
  flow: Record<string, { tool: string; recipe: string | null; overrides: Record<string, unknown> }>;
  environment?: Record<string, unknown>;
  lsf?: Record<string, unknown>;
  dft?: Record<string, unknown>;
  hooks?: Record<string, unknown>[];
  runs_dir: string;
}

export interface TechDef {
  tech: { name: string; node?: string | null; process?: string | null; description?: string | null };
  vars: Record<string, string>;
  libraries: LibraryCorner[];
}

export interface TechResponse {
  path: string | null;
  tech: TechDef | null;
  resolved_vars: Record<string, string>;
  resolved_libraries: LibraryCorner[];
}

export interface PipelineStageResult {
  stage: string;
  run_dir: string;
  exec_status: string;
  gate_status: string | null;
  suggestions: string[];
  halt: string | null;
}

export interface GateResult {
  id: string;
  metric: string;
  check: string;
  value: number | null;
  passed: boolean | null;
  on_fail: string;
  message?: string | null;
}

export interface IngestResult {
  metrics: Record<string, number | null>;
  missing_reports: string[];
  gates: GateResult[];
  suggestions: string[];
  status: "pass" | "warn" | "stop" | "incomplete";
}

export interface StageStatus {
  stage: string;
  title?: string | null;
  order: number;
  groups: string[];
  tool: string | null;
  recipe: string | null;
  configured: boolean;
  latest_run: RunSummary | null;
}

export interface Summary {
  design: {
    name: string;
    top: string;
    rtl_language: string;
    rtl_files: string[];
    include_dirs: string[];
    defines: Record<string, string>;
    sdc_files: string[];
    upf_files: string[];
  };
  vars: Record<string, string>; // effective (tech-merged) vars
  tech_path: string | null;
  tech_name: string | null;
  stages: StageStatus[];
  project_dir: string;
}

export interface PreviewResponse {
  stage: string;
  tool: string;
  recipe: string | null;
  script: string;
  params: Record<string, SlotValue>;
}

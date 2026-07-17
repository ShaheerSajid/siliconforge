"""Run lifecycle for the generate + parse loop.

generate:  bind slots -> render script -> runs/<stage>/<run-id>/ containing the
           script, a manifest (audit trail of every bound value), and a snapshot
           of the exact tool mapping used (reproducible even as mappings evolve).
user:      executes the script in their own EDA environment (interactive/LSF/…).
ingest:    parse reports via the tool's metric patterns -> metrics.yaml, evaluate
           gates/decisions -> gates.yaml.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .binding import bind_slots
from .errors import RunError
from .gates import evaluate_knowledge
from .loader import Project
from .metrics import extract_metrics
from .models import (
    IngestResult,
    MetricSpec,
    RunManifest,
    SlotValue,
    StageChoice,
)
from .render import render_script

SCRIPT_NAME = "run.tcl"
MANIFEST_NAME = "manifest.yaml"
SNAPSHOT_NAME = "mapping.yaml"
METRICS_NAME = "metrics.yaml"
GATES_NAME = "gates.yaml"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_choice(
    project: Project, stage: str, tool_id: str | None, recipe: str | None
) -> StageChoice:
    """Stage choice = design.yaml's flow entry, overridable per call."""
    base = project.design.flow.get(stage)
    tool = tool_id or (base.tool if base else None)
    if not tool:
        raise RunError(
            f"no tool chosen for stage '{stage}' — set flow.{stage}.tool in design.yaml "
            f"or pass --tool"
        )
    return StageChoice(
        tool=tool,
        recipe=recipe if recipe is not None else (base.recipe if base else None),
        overrides=base.overrides if base else {},
    )


def _next_run_id(runs_stage_dir: Path, stage: str, tool: str) -> str:
    pattern = re.compile(rf"^{re.escape(stage)}-{re.escape(tool)}-(\d+)$")
    highest = 0
    if runs_stage_dir.is_dir():
        for p in runs_stage_dir.iterdir():
            m = pattern.match(p.name)
            if m:
                highest = max(highest, int(m.group(1)))
    return f"{stage}-{tool}-{highest + 1:04d}"


def generate_run(
    project: Project,
    stage: str,
    tool_id: str | None = None,
    recipe: str | None = None,
    overrides: dict[str, SlotValue] | None = None,
) -> tuple[Path, RunManifest, str]:
    """Create a run directory with script + manifest + mapping snapshot."""
    flow = project.flow(stage)
    choice = resolve_choice(project, stage, tool_id, recipe)
    tool = project.tool(choice.tool)
    slots = bind_slots(project, flow, choice, overrides)

    runs_stage_dir = project.runs_root / stage
    run_id = _next_run_id(runs_stage_dir, stage, tool.tool)
    created = _now()
    script = render_script(
        tool, flow, slots, design_name=project.design.design.name,
        run_id=run_id, created=created,
    )

    run_dir = runs_stage_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / SCRIPT_NAME).write_text(script)

    reports = {spec.slot: str(slots[spec.slot]) for spec in flow.reports.values()}
    outputs = {spec.slot: str(slots[spec.slot]) for spec in flow.outputs.values()}
    # Pre-create report/output dirs so the tool's '>' redirections succeed.
    for rel in list(reports.values()) + list(outputs.values()):
        parent = (run_dir / rel).parent
        parent.mkdir(parents=True, exist_ok=True)

    params = {name: slots.get(name) for name in flow.params}
    manifest = RunManifest(
        run_id=run_id, stage=stage, tool=tool.tool, created=created,
        design=project.design.design.name, params=params,
        reports=reports, outputs=outputs,
        script=SCRIPT_NAME, mapping_snapshot=SNAPSHOT_NAME,
    )
    _dump_yaml(manifest.model_dump(), run_dir / MANIFEST_NAME)

    snapshot = {
        "tool": tool.tool,
        "stage": stage,
        "groups": tool.stages[stage].model_dump(exclude_none=True)["groups"],
        "raw": tool.stages[stage].model_dump(exclude_none=True).get("raw", []),
        "metrics": {k: v.model_dump(by_alias=True, exclude_none=True) for k, v in tool.metrics.items()},
    }
    _dump_yaml(snapshot, run_dir / SNAPSHOT_NAME)
    return run_dir, manifest, script


def load_manifest(run_dir: Path) -> RunManifest:
    path = Path(run_dir) / MANIFEST_NAME
    if not path.is_file():
        raise RunError(f"{run_dir}: not a run directory (no {MANIFEST_NAME})")
    return RunManifest.model_validate(yaml.safe_load(path.read_text()))


def _snapshot_metric_specs(run_dir: Path) -> dict[str, MetricSpec] | None:
    """Prefer the snapshotted patterns: reproducible even if the tool file changed."""
    path = Path(run_dir) / SNAPSHOT_NAME
    if not path.is_file():
        return None
    data = yaml.safe_load(path.read_text()) or {}
    raw = data.get("metrics") or {}
    return {name: MetricSpec.model_validate(spec) for name, spec in raw.items()}


def ingest_run(project: Project, run_dir: str | Path) -> IngestResult:
    """Parse reports, evaluate gates, persist metrics.yaml + gates.yaml."""
    run_dir = Path(run_dir)
    manifest = load_manifest(run_dir)
    flow = project.flow(manifest.stage)

    metric_specs = _snapshot_metric_specs(run_dir)
    if metric_specs is None:
        metric_specs = project.tool(manifest.tool).metrics

    report_files = {slot: run_dir / rel for slot, rel in manifest.reports.items()}
    metrics, missing = extract_metrics(metric_specs, report_files)
    result = evaluate_knowledge(flow.knowledge, metrics, missing)

    _dump_yaml({"metrics": result.metrics, "missing_reports": result.missing_reports},
               run_dir / METRICS_NAME)
    _dump_yaml(result.model_dump(), run_dir / GATES_NAME)
    return result


def load_ingest_result(run_dir: Path) -> IngestResult | None:
    path = Path(run_dir) / GATES_NAME
    if not path.is_file():
        return None
    return IngestResult.model_validate(yaml.safe_load(path.read_text()))


def list_runs(project: Project, stage: str | None = None) -> list[dict]:
    """Summaries for the dashboard/CLI, newest first."""
    out: list[dict] = []
    root = project.runs_root
    if not root.is_dir():
        return out
    stage_dirs = [root / stage] if stage else sorted(p for p in root.iterdir() if p.is_dir())
    for sdir in stage_dirs:
        if not sdir.is_dir():
            continue
        for run_dir in sorted(p for p in sdir.iterdir() if p.is_dir()):
            try:
                manifest = load_manifest(run_dir)
            except RunError:
                continue
            ingest = load_ingest_result(run_dir)
            out.append(
                {
                    "run_id": manifest.run_id,
                    "stage": manifest.stage,
                    "tool": manifest.tool,
                    "created": manifest.created,
                    "params": manifest.params,
                    "path": str(run_dir),
                    "ingested": ingest is not None,
                    "status": ingest.status if ingest else None,
                    "metrics": ingest.metrics if ingest else {},
                    "suggestions": ingest.suggestions if ingest else [],
                }
            )
    out.sort(key=lambda r: r["created"], reverse=True)
    return out


def _dump_yaml(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)

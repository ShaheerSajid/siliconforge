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
from pathlib import Path

import yaml

from .binding import bind_slots
from .errors import RunError
from .gates import evaluate_knowledge
from .loader import Project
from .metrics import extract_metrics
from .models import (
    ExecState,
    IngestResult,
    MetricSpec,
    RunManifest,
    SlotValue,
    StageChoice,
)
from .render import render_script
from .runners import build_launch_command, get_runner
from .util import dump_yaml as _dump_yaml
from .util import now_iso as _now

SCRIPT_NAME = "run.tcl"
MANIFEST_NAME = "manifest.yaml"
SNAPSHOT_NAME = "mapping.yaml"
METRICS_NAME = "metrics.yaml"
GATES_NAME = "gates.yaml"
EXEC_NAME = "exec.yaml"


def stage_hooks(project: Project, stage: str, tool_id: str):
    """Project hooks that apply to this stage + tool (tool=None means any tool)."""
    return [
        h for h in project.design.hooks
        if h.stage == stage and (h.tool is None or h.tool == tool_id)
    ]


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
        lsf=base.lsf if base else None,  # keep the returned choice authoritative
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


def _handoff_ok(run_dir: Path, manifest: RunManifest) -> bool:
    """Is this run a valid handoff source?

    Manifest outputs are written at GENERATE time, so they say nothing about
    whether the run ever produced them. Accept a run only if it executed
    successfully, or (manual execution — no exec.yaml) its output files actually
    exist on disk. A failed/running run is never a source.
    """
    if not manifest.outputs:
        return False
    exec_state = load_exec_state(run_dir)
    if exec_state is not None:
        return exec_state.status == "succeeded"
    return all((run_dir / rel).exists() for rel in manifest.outputs.values())


def _prev_outputs(project: Project, stage: str) -> dict[str, str]:
    """Absolute output paths handed off from the preceding stage's newest run.

    Walks stages with a smaller ``flow.order`` (nearest first) and returns the
    ``manifest.outputs`` (slot -> absolute path) of the newest VALID run (see
    :func:`_handoff_ok`). Scans run dirs directly (manifest + exec only) instead
    of ``list_runs`` — no need to load ingest results for every historical run.
    """
    cur_order = project.flow(stage).order
    earlier = sorted(
        (f for f in project.flows() if f.order < cur_order),
        key=lambda f: f.order,
        reverse=True,
    )
    for flow in earlier:
        stage_dir = project.runs_root / flow.stage
        if not stage_dir.is_dir():
            continue
        candidates = []
        for run_dir in (p for p in stage_dir.iterdir() if p.is_dir()):
            try:
                manifest = load_manifest(run_dir)
            except RunError:
                continue
            candidates.append((manifest.created, run_dir, manifest))
        for _, run_dir, manifest in sorted(
            candidates, key=lambda c: (c[0], c[1].name), reverse=True
        ):  # newest first
            if _handoff_ok(run_dir, manifest):
                return {
                    slot: str((run_dir / rel).resolve())
                    for slot, rel in manifest.outputs.items()
                }
    return {}


def preview_stage(
    project: Project,
    stage: str,
    tool_id: str | None = None,
    recipe: str | None = None,
    overrides: dict[str, SlotValue] | None = None,
) -> dict:
    """Render a stage without creating a run — the one preview path (CLI + API).

    Paths stay relative (illustrative); ``generate_run`` is the resolving twin.
    """
    flow = project.flow(stage)
    choice = resolve_choice(project, stage, tool_id, recipe)
    tool = project.tool(choice.tool)
    slots = bind_slots(project, flow, choice, overrides)
    script = render_script(
        tool, flow, slots, design_name=project.design.design.name,
        hooks=stage_hooks(project, stage, tool.tool),
    )
    return {
        "stage": stage,
        "tool": choice.tool,
        "recipe": choice.recipe,
        "script": script,
        "params": {name: slots.get(name) for name in flow.params},
    }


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
    # resolve_paths: the script runs with cwd=<run_dir>, so input files must be
    # absolute (relative to the project root) to be found. prev_outputs feeds the
    # `from: prev.*` stage-handoff inputs from the preceding stage's run.
    slots = bind_slots(
        project, flow, choice, overrides,
        resolve_paths=True, prev_outputs=_prev_outputs(project, stage),
    )

    runs_stage_dir = project.runs_root / stage
    created = _now()
    # Scan-then-mkdir races with concurrent generators (two callers can compute
    # the same id); mkdir(exist_ok=False) is the atomic arbiter — on collision,
    # rescan and try the next id.
    for _attempt in range(20):
        run_id = _next_run_id(runs_stage_dir, stage, tool.tool)
        run_dir = runs_stage_dir / run_id
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            continue
    else:
        raise RunError(f"could not allocate a run id under {runs_stage_dir} (20 collisions)")
    script = render_script(
        tool, flow, slots, design_name=project.design.design.name,
        run_id=run_id, created=created, hooks=stage_hooks(project, stage, tool.tool),
    )
    (run_dir / SCRIPT_NAME).write_text(script)

    # Manifest reports = only the slots THIS script will actually produce: a
    # slot whose (guarded) command didn't render never appears in the script
    # text, so a non-UPF design doesn't carry rpt.mv_check around as forever-
    # "missing". All declared slots are still bound for rendering above.
    reports = {
        spec.slot: str(slots[spec.slot])
        for spec in flow.reports.values()
        if str(slots[spec.slot]) in script
    }
    outputs = {spec.slot: str(slots[spec.slot]) for spec in flow.outputs.values()}
    # Pre-create report/output dirs so the tool's '>' redirections succeed.
    for rel in list(reports.values()) + list(outputs.values()):
        parent = (run_dir / rel).parent
        parent.mkdir(parents=True, exist_ok=True)

    params = {name: slots.get(name) for name in flow.params}
    inputs = {name: slots.get(name) for name in flow.inputs}
    manifest = RunManifest(
        run_id=run_id, stage=stage, tool=tool.tool, created=created,
        design=project.design.design.name, params=params, inputs=inputs,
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
    # Stage-scope the tool's metric dict: only metrics whose source report slot
    # belongs to THIS stage are meaningful here. Without this, every stage
    # reports other stages' slots as "missing" and fills the GUI with null rows
    # (e.g. floorplan listing rpt.drc / rpt.clock_qor).
    metric_specs = {
        name: spec for name, spec in metric_specs.items()
        if spec.from_ in manifest.reports
    }

    report_files = {slot: run_dir / rel for slot, rel in manifest.reports.items()}
    metrics, missing = extract_metrics(metric_specs, report_files)
    result = evaluate_knowledge(flow.knowledge, metrics, missing, inputs=manifest.inputs)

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
            exec_state = load_exec_state(run_dir)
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
                    "exec_status": exec_state.status if exec_state else None,
                    "backend": exec_state.backend if exec_state else None,
                }
            )
    out.sort(key=lambda r: r["created"], reverse=True)
    return out


# --------------------------------------------------------------------------- #
# Execution layer: launch a run, track state, orchestrate the pipeline.
# --------------------------------------------------------------------------- #
def load_exec_state(run_dir: str | Path) -> ExecState | None:
    path = Path(run_dir) / EXEC_NAME
    if not path.is_file():
        return None
    return ExecState.model_validate(yaml.safe_load(path.read_text()))


def read_log(run_dir: str | Path, tail: int | None = None) -> str:
    path = Path(run_dir) / "log.txt"
    if not path.is_file():
        return ""
    text = path.read_text(errors="replace")
    if tail is not None:
        return "\n".join(text.splitlines()[-tail:])
    return text


def _lsf_for(project: Project, stage: str):
    choice = project.design.flow.get(stage)
    if choice and choice.lsf is not None:
        return choice.lsf
    return project.design.lsf


def execute_run(
    project: Project, run_dir: str | Path, backend: str = "local", wait: bool = True
) -> ExecState:
    """Launch a generated run via the chosen backend; persist exec.yaml."""
    run_dir = Path(run_dir)
    manifest = load_manifest(run_dir)
    tool = project.tool(manifest.tool)
    if tool.launch is None:
        raise RunError(
            f"tool '{tool.tool}' has no 'launch:' block — add one so SiliconForge can run it"
        )
    cmd = build_launch_command(tool.launch, manifest.script)
    # Site/licensing prefix (e.g. faketime) applies to every backend uniformly.
    cmd = list(project.design.environment.command_prefix) + cmd
    runner = get_runner(backend)
    lsf = _lsf_for(project, manifest.stage) if backend == "lsf" else None
    state = runner.submit(
        run_dir, cmd, tool.launch, project.design.environment, manifest.run_id, lsf
    )
    _dump_yaml(state.model_dump(), run_dir / EXEC_NAME)
    if wait:
        state = runner.wait(run_dir, state, tool.launch, interval=0.3 if backend == "local" else 5.0)
        _dump_yaml(state.model_dump(), run_dir / EXEC_NAME)
    return state


def refresh_exec(project: Project, run_dir: str | Path) -> ExecState | None:
    """Poll a non-terminal run's backend and persist the updated state."""
    run_dir = Path(run_dir)
    state = load_exec_state(run_dir)
    if state is None or state.status in ("succeeded", "failed"):
        return state
    tool = project.tool(load_manifest(run_dir).tool)
    if tool.launch is None:
        return state
    state = get_runner(state.backend).poll(run_dir, state, tool.launch)
    _dump_yaml(state.model_dump(), run_dir / EXEC_NAME)
    return state


def run_stage(
    project: Project,
    stage: str,
    tool_id: str | None = None,
    recipe: str | None = None,
    overrides: dict[str, SlotValue] | None = None,
    backend: str = "local",
    wait: bool = True,
) -> tuple[Path, ExecState, IngestResult | None]:
    """Generate -> execute -> (on success) ingest."""
    run_dir, _manifest, _script = generate_run(project, stage, tool_id, recipe, overrides)
    state = execute_run(project, run_dir, backend, wait)
    ingest = ingest_run(project, run_dir) if state.status == "succeeded" else None
    return run_dir, state, ingest


def ordered_stages(
    project: Project, from_stage: str | None = None, to_stage: str | None = None
) -> list[str]:
    """Configured stages in pipeline order (by flow.order), optionally sliced."""
    flows = sorted(project.flows(), key=lambda f: (f.order, f.stage))
    stages = [f.stage for f in flows if f.stage in project.design.flow]
    if from_stage and from_stage in stages:
        stages = stages[stages.index(from_stage):]
    if to_stage and to_stage in stages:
        stages = stages[: stages.index(to_stage) + 1]
    return stages


def run_pipeline(
    project: Project,
    from_stage: str | None = None,
    to_stage: str | None = None,
    backend: str = "local",
) -> list[dict]:
    """Run configured stages in order, ingesting + gating between each.

    Halts on the first execution failure or ``stop`` gate — the metric-gated
    closure loop as automation.
    """
    results: list[dict] = []
    for stage in ordered_stages(project, from_stage, to_stage):
        run_dir, state, ingest = run_stage(project, stage, backend=backend, wait=True)
        entry = {
            "stage": stage,
            "run_dir": str(run_dir),
            "exec_status": state.status,
            "gate_status": ingest.status if ingest else None,
            "suggestions": ingest.suggestions if ingest else [],
            "halt": None,
        }
        if state.status != "succeeded":
            entry["halt"] = "execution failed"
            results.append(entry)
            break
        if ingest and ingest.status == "stop":
            entry["halt"] = "stop gate"
            results.append(entry)
            break
        results.append(entry)
    return results

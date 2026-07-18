"""Core engine: schemas, loading, binding, rendering, metrics, gates, runs."""

from .binding import bind_slots
from .errors import BindError, LoadError, RenderError, RunError, SFError
from .gates import evaluate_knowledge
from .loader import PACKAGED_DATA, Issue, Project
from .metrics import extract_metrics
from .render import render_script
from .runs import (
    execute_run,
    generate_run,
    ingest_run,
    list_runs,
    load_exec_state,
    load_manifest,
    ordered_stages,
    preview_stage,
    read_log,
    refresh_exec,
    resolve_choice,
    run_pipeline,
    run_stage,
    stage_hooks,
)

__all__ = [
    "PACKAGED_DATA",
    "BindError",
    "Issue",
    "LoadError",
    "Project",
    "RenderError",
    "RunError",
    "SFError",
    "bind_slots",
    "evaluate_knowledge",
    "execute_run",
    "extract_metrics",
    "generate_run",
    "ingest_run",
    "list_runs",
    "load_exec_state",
    "load_manifest",
    "ordered_stages",
    "preview_stage",
    "read_log",
    "refresh_exec",
    "render_script",
    "resolve_choice",
    "run_pipeline",
    "run_stage",
    "stage_hooks",
]

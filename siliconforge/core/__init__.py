"""Core engine: schemas, loading, binding, rendering, metrics, gates, runs."""

from .binding import bind_slots
from .errors import BindError, LoadError, RenderError, RunError, SFError
from .gates import evaluate_knowledge
from .loader import PACKAGED_DATA, Issue, Project
from .metrics import extract_metrics
from .render import render_script
from .runs import generate_run, ingest_run, list_runs, load_manifest, resolve_choice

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
    "extract_metrics",
    "generate_run",
    "ingest_run",
    "list_runs",
    "load_manifest",
    "render_script",
    "resolve_choice",
]

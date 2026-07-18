"""Metric extraction: tool reports -> canonical numbers.

Each tool's YAML declares, per canonical metric name, which report slot to read
and a regex whose first capture group is the value (with optional unit scaling).
Gates and decisions only ever see canonical names, so methodology stays
tool-agnostic while parsing stays tool-accurate.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .models import MetricSpec


@lru_cache(maxsize=256)
def _compiled(pattern: str) -> re.Pattern:
    """Patterns repeat across every ingest — compile once."""
    return re.compile(pattern, re.MULTILINE)


def extract_metrics(
    metric_specs: dict[str, MetricSpec],
    report_files: dict[str, Path],
) -> tuple[dict[str, float | None], list[str]]:
    """Parse all metrics. Returns (metrics, missing_report_slots).

    A metric is ``None`` when its report is absent or the pattern found no
    match — never an exception: partial ingest is a normal situation (e.g. the
    user only ran timing so far).
    """
    metrics: dict[str, float | None] = {}
    missing: list[str] = []
    text_cache: dict[str, str | None] = {}

    for name, spec in metric_specs.items():
        path = report_files.get(spec.from_)
        if spec.from_ not in text_cache:
            if path is None or not Path(path).is_file():
                text_cache[spec.from_] = None
                missing.append(spec.from_)
            else:
                text_cache[spec.from_] = Path(path).read_text(errors="replace")
        text = text_cache[spec.from_]
        if text is None:
            metrics[name] = None
            continue
        # Wordy clean case ("Found no problems...") -> 0, no number to capture.
        if spec.clean_pattern and _compiled(spec.clean_pattern).search(text):
            metrics[name] = 0.0
            continue
        m = _compiled(spec.pattern).search(text)
        if not m:
            metrics[name] = None
            continue
        try:
            metrics[name] = float(m.group(1)) * spec.scale
        except (ValueError, IndexError):
            metrics[name] = None
    return metrics, sorted(set(missing))

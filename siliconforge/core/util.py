"""Small shared helpers (single home for things three modules were duplicating)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

# {slot} / {dotted.slot} references inside command args, path templates, hooks.
SLOT_RE = re.compile(r"\{([A-Za-z_][\w.]*)\}")


def now_iso() -> str:
    """UTC timestamp, second precision — run manifests and exec states."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dump_yaml(data: dict, path: Path) -> None:
    """Write a mapping as YAML, creating parent dirs (safe_dump, stable order)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)

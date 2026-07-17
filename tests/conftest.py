from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from siliconforge.core import Project

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "examples" / "counter"


@pytest.fixture()
def example_dir(tmp_path: Path) -> Path:
    """A throwaway copy of the example project (runs/ writes stay isolated)."""
    dst = tmp_path / "counter"
    shutil.copytree(EXAMPLE, dst, ignore=shutil.ignore_patterns("runs"))
    return dst


@pytest.fixture()
def project(example_dir: Path) -> Project:
    return Project(example_dir)

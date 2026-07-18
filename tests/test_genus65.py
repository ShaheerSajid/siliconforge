"""Genus metric patterns verified against REAL Genus 20.10 reports (TSMC 65nm).

The fixtures in examples/counter65/sample_reports/genus/ are actual output from a
real synthesis run in the container, so this guards the regexes in
data/tools/genus.yaml against real-world formatting — not synthetic samples.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from siliconforge.core import Project
from siliconforge.core.metrics import extract_metrics

REPO = Path(__file__).resolve().parent.parent
C65 = REPO / "examples" / "counter65"
FIX = C65 / "sample_reports" / "genus"


def test_genus_metrics_parse_real_65nm_reports() -> None:
    genus = Project(C65).tool("genus")
    reports = {
        "rpt.timing": FIX / "timing.rpt",
        "rpt.area": FIX / "area.rpt",
        "rpt.power": FIX / "power.rpt",
    }
    metrics, missing = extract_metrics(genus.metrics, reports)
    assert missing == []
    assert metrics["worst_slack_ns"] == pytest.approx(1.492)  # 1492 ps -> ns
    assert metrics["cell_area_um2"] == pytest.approx(114.84)
    assert metrics["total_power_mw"] == pytest.approx(0.0622783)  # 6.22783e-05 W -> mW

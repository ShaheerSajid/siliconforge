"""Innovus metric patterns verified against REAL Innovus 20.1 P&R reports (65nm).

Fixtures in examples/counter65/sample_reports/innovus/ are actual output from a
real place/CTS/route run in the container (a full RTL->GDS of the counter65 MAC
on TSMC 65nm), guarding the regexes in data/tools/innovus.yaml against real
formatting — including the DRC one that must read the "Verification Complete"
summary, not a sub-area coordinate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from siliconforge.core import Project
from siliconforge.core.metrics import extract_metrics

REPO = Path(__file__).resolve().parent.parent
C65 = REPO / "examples" / "counter65"
FIX = C65 / "sample_reports" / "innovus"


def test_innovus_metrics_parse_real_65nm_reports() -> None:
    innovus = Project(C65).tool("innovus")
    reports = {
        "rpt.global_timing": FIX / "place_global_timing.rpt",  # report_timing
        "rpt.congestion": FIX / "place_congestion.rpt",  # reportCongestion -overflow
        "rpt.clock_qor": FIX / "cts_clock_qor.rpt",  # report_clock_timing -type summary
        "rpt.drc": FIX / "route_drc.rpt",  # verify_drc
    }
    metrics, _missing = extract_metrics(innovus.metrics, reports)
    assert metrics["worst_slack_ns"] == pytest.approx(2.972)
    assert metrics["congestion_overflow"] == pytest.approx(0.0)
    assert metrics["clock_skew_ns"] == pytest.approx(0.002)
    assert metrics["drc_violations"] == pytest.approx(0.0)  # NOT 46 (a coordinate)


def test_clock_skew_parses_type_skew_shape() -> None:
    # report_clock_timing -type skew: a bare Skew/Latency table with no
    # "Maximum skew:" label (real output captured from a 65nm CTS run).
    innovus = Project(C65).tool("innovus")
    metrics, _ = extract_metrics(
        innovus.metrics, {"rpt.clock_qor": FIX / "cts_clock_qor_typeskew.rpt"}
    )
    assert metrics["clock_skew_ns"] == pytest.approx(0.002)

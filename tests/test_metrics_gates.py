"""Parse + gate tests against captured sample reports (no licenses needed)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from siliconforge.core import Project, generate_run, ingest_run, list_runs
from siliconforge.core.gates import evaluate_knowledge
from siliconforge.core.metrics import extract_metrics


def _sample(project_dir: Path, vendor: str) -> Path:
    return project_dir / "sample_reports" / vendor


def test_genus_metric_extraction(project: Project, example_dir: Path) -> None:
    tool = project.tool("genus")
    reports = {
        "rpt.timing": _sample(example_dir, "genus") / "timing.rpt",
        "rpt.area": _sample(example_dir, "genus") / "area.rpt",
        "rpt.power": _sample(example_dir, "genus") / "power.rpt",
    }
    metrics, missing = extract_metrics(tool.metrics, reports)
    assert missing == []
    assert metrics["worst_slack_ns"] == pytest.approx(0.12)  # 120 ps scaled
    assert metrics["cell_area_um2"] == pytest.approx(123.456)
    assert metrics["total_power_mw"] == pytest.approx(1.234)


def test_dc_metric_extraction(project: Project, example_dir: Path) -> None:
    tool = project.tool("dc")
    reports = {
        "rpt.timing": _sample(example_dir, "dc") / "timing.rpt",
        "rpt.area": _sample(example_dir, "dc") / "area.rpt",
        "rpt.power": _sample(example_dir, "dc") / "power.rpt",
    }
    metrics, missing = extract_metrics(tool.metrics, reports)
    assert missing == []
    assert metrics["worst_slack_ns"] == pytest.approx(0.12)  # same canonical value
    assert metrics["cell_area_um2"] == pytest.approx(123.456)
    assert metrics["total_power_mw"] == pytest.approx(1.100)


def test_missing_report_yields_none_not_crash(project: Project) -> None:
    tool = project.tool("genus")
    metrics, missing = extract_metrics(tool.metrics, {})
    assert set(missing) == {"rpt.timing", "rpt.area", "rpt.power"}
    assert all(v is None for v in metrics.values())


def test_gates_pass_and_decisions_silent(project: Project) -> None:
    knowledge = project.flow("synthesis").knowledge
    result = evaluate_knowledge(knowledge, {"worst_slack_ns": 0.12, "cell_area_um2": 123.4})
    assert result.status == "pass"
    assert result.suggestions == []


def test_gates_warn_and_decisions_trigger_on_negative_slack(project: Project) -> None:
    knowledge = project.flow("synthesis").knowledge
    result = evaluate_knowledge(knowledge, {"worst_slack_ns": -0.2, "cell_area_um2": 123.4})
    assert result.status == "warn"
    failed = [g for g in result.gates if g.passed is False]
    assert [g.id for g in failed] == ["setup_slack_ok"]
    # Expert reaction captured in the flow surfaces as a suggestion.
    assert any("effort" in s.lower() for s in result.suggestions)
    # The harsher rule (< -0.5) must NOT trigger at -0.2.
    assert not any("architecture" in s.lower() for s in result.suggestions)


def test_gate_stop_beats_warn(project: Project) -> None:
    knowledge = project.flow("synthesis").knowledge
    result = evaluate_knowledge(knowledge, {"worst_slack_ns": -0.2, "cell_area_um2": 0.0})
    assert result.status == "stop"  # area_parsed is on_fail: stop


def test_no_data_is_incomplete_not_pass(project: Project) -> None:
    knowledge = project.flow("synthesis").knowledge
    result = evaluate_knowledge(knowledge, {"worst_slack_ns": 0.5, "cell_area_um2": None})
    assert result.status == "incomplete"


def test_generate_then_ingest_end_to_end(project: Project, example_dir: Path) -> None:
    """The full loop: generate -> (tool 'runs') -> ingest -> gates + dashboard."""
    run_dir, manifest, script = generate_run(project, "synthesis")
    assert manifest.tool == "genus"
    assert (run_dir / "run.tcl").read_text() == script
    assert (run_dir / "mapping.yaml").is_file()  # reproducibility snapshot

    # Simulate the user's EDA run by dropping in the captured reports.
    for rpt in _sample(example_dir, "genus").glob("*.rpt"):
        shutil.copy(rpt, run_dir / "reports" / rpt.name)

    result = ingest_run(project, run_dir)
    assert result.status == "pass"
    assert result.metrics["worst_slack_ns"] == pytest.approx(0.12)
    assert (run_dir / "metrics.yaml").is_file()
    assert (run_dir / "gates.yaml").is_file()

    rows = list_runs(project)
    assert len(rows) == 1
    assert rows[0]["run_id"] == manifest.run_id
    assert rows[0]["status"] == "pass"


def test_ingest_uses_mapping_snapshot_after_tool_edit(project: Project, example_dir: Path) -> None:
    """Reproducibility: ingest honors the snapshot even if the tool file changes."""
    run_dir, _, _ = generate_run(project, "synthesis")
    for rpt in _sample(example_dir, "genus").glob("*.rpt"):
        shutil.copy(rpt, run_dir / "reports" / rpt.name)
    # Sabotage the live tool metrics; the snapshot must win.
    project.tool("genus").metrics["worst_slack_ns"].pattern = r"WILL_NEVER_MATCH(\d+)"
    result = ingest_run(project, run_dir)
    assert result.metrics["worst_slack_ns"] == pytest.approx(0.12)

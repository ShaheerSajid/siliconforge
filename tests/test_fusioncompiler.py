"""Fusion Compiler: the full Synopsys RTL->GDS flow, block handoff, MV, gates."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siliconforge.api.server import create_app
from siliconforge.core import (
    Project,
    bind_slots,
    generate_run,
    ingest_run,
    render_script,
    resolve_choice,
)

REPO = Path(__file__).resolve().parent.parent
MV_EXAMPLE = REPO / "examples" / "mv_two_domain"
COUNTER_EXAMPLE = REPO / "examples" / "counter"

STAGES = ["synthesis", "floorplan", "place", "cts", "route"]
# Expected block chain: each stage opens the previous label, saves its own.
CHAIN = {
    "floorplan": ("synth", "floorplan"),
    "place": ("floorplan", "place"),
    "cts": ("place", "cts"),
    "route": ("cts", "route"),
}


@pytest.fixture()
def mv_dir(tmp_path: Path) -> Path:
    dst = tmp_path / "mv"
    shutil.copytree(MV_EXAMPLE, dst, ignore=shutil.ignore_patterns("runs"))
    return dst


@pytest.fixture()
def mv_project(mv_dir: Path) -> Project:
    return Project(mv_dir)


@pytest.fixture()
def counter_dir(tmp_path: Path) -> Path:
    dst = tmp_path / "counter"
    shutil.copytree(COUNTER_EXAMPLE, dst, ignore=shutil.ignore_patterns("runs"))
    return dst


def _script(project: Project, stage: str, tool: str = "fusioncompiler", overrides=None) -> str:
    flow = project.flow(stage)
    choice = resolve_choice(project, stage, tool, None)
    slots = bind_slots(project, flow, choice, overrides or {})
    return render_script(project.tool(tool), flow, slots)


# --------------------------------------------------------------------------- #
# Scripts: grounded FC commands per stage
# --------------------------------------------------------------------------- #
def test_fc_synthesis_script(mv_project: Project) -> None:
    s = _script(mv_project, "synthesis")
    for line in [
        "create_lib ./work/mv_top.nlib -ref_libs {/pdks/example/ndm/stdcells.ndm",
        "read_parasitic_tech -tlup /pdks/example/rc/max.tluplus",
        "analyze -format sverilog {rtl/mv_top.sv}",
        "elaborate mv_top",
        "set_top_module mv_top",
        "load_upf upf/mv_top.upf",  # NOT read_upf
        "commit_upf",
        "read_sdc constraints/mv_top.sdc",
        "compile_fusion",
        "report_global_timing > reports/global_timing.rpt",
        "check_mv_design > reports/mv_check.rpt",
        "save_block -label synth",
        "save_lib",
    ]:
        assert line in s, f"missing: {line}"
    assert "read_upf" not in s  # the command does not exist in FC
    assert "read_ndm" not in s


def test_fc_block_handoff_chain(mv_project: Project) -> None:
    """Each physical stage opens the prior label and saves the next (NDM blocks)."""
    for stage, (block_in, block_out) in CHAIN.items():
        s = _script(mv_project, stage)
        assert "open_lib ./work/mv_top.nlib" in s
        assert f"open_block mv_top:{block_in}" in s, f"{stage} should open {block_in}"
        assert f"save_block -label {block_out}" in s, f"{stage} should save {block_out}"


def test_fc_route_writes_signoff_products(mv_project: Project) -> None:
    s = _script(mv_project, "route")
    assert "route_auto" in s
    # route_opt is emitted twice as a command (the rationale comment mentions it too).
    assert len([ln for ln in s.splitlines() if ln.strip() == "route_opt"]) == 2
    assert "write_verilog -hierarchy all outputs/mv_top.routed.v" in s
    assert "write_def -version 5.8 outputs/mv_top.routed.def" in s
    assert "write_gds outputs/mv_top.gds" in s
    assert "save_upf outputs/mv_top.out.upf" in s  # UPF written for MV design


def test_fc_floorplan_creates_voltage_area(mv_project: Project) -> None:
    s = _script(mv_project, "floorplan")
    assert "create_voltage_area -power_domains PD_SW" in s
    assert "check_mv_design > reports/mv_check.rpt" in s


def test_flat_design_skips_upf_and_mv(counter_dir: Path) -> None:
    """Counter has no UPF: FC synthesis must omit load_upf / commit_upf / MV check."""
    project = Project(counter_dir)
    s = _script(project, "synthesis")
    assert "load_upf" not in s
    assert "commit_upf" not in s
    assert "check_mv_design" not in s
    assert "compile_fusion" in s  # but the rest of the flow is intact


def test_same_synthesis_intent_three_tools(mv_project: Project) -> None:
    """Portability: one synthesis flow, three tools, each its own native compile."""
    genus = _script(mv_project, "synthesis", tool="genus")
    dc = _script(mv_project, "synthesis", tool="dc")
    fc = _script(mv_project, "synthesis", tool="fusioncompiler")
    assert "syn_generic" in genus
    assert "compile_ultra" in dc
    assert "compile_fusion" in fc
    # All three consume the same portable SDC intent.
    for s in (genus, dc, fc):
        assert "constraints/mv_top.sdc" in s


# --------------------------------------------------------------------------- #
# Metrics + gates (grounded regexes against the sample reports)
# --------------------------------------------------------------------------- #
def _run_and_ingest(project: Project, mv_dir: Path, stage: str):
    run_dir, manifest, _ = generate_run(project, stage)
    sample = mv_dir / "sample_reports" / "fusioncompiler" / stage
    for rpt in sample.glob("*.rpt"):
        shutil.copy(rpt, run_dir / "reports" / rpt.name)
    return run_dir, ingest_run(project, run_dir)


def test_fc_synthesis_metrics_and_gates(mv_project: Project, mv_dir: Path) -> None:
    _, result = _run_and_ingest(mv_project, mv_dir, "synthesis")
    assert result.status == "pass"
    assert result.metrics["worst_slack_ns"] == pytest.approx(0.061)
    assert result.metrics["cell_area_um2"] == pytest.approx(18530.0)
    assert result.metrics["total_power_mw"] == pytest.approx(1.23)
    assert result.metrics["mv_violations"] == 0


def test_route_drc_and_congestion_clean(mv_project: Project, mv_dir: Path) -> None:
    _, result = _run_and_ingest(mv_project, mv_dir, "route")
    assert result.status == "pass"
    assert result.metrics["drc_violations"] == 0
    assert result.metrics["congestion_overflow"] == 0


def test_cts_skew_metric(mv_project: Project, mv_dir: Path) -> None:
    _, result = _run_and_ingest(mv_project, mv_dir, "cts")
    assert result.metrics["clock_skew_ns"] == pytest.approx(0.086)
    assert result.status == "pass"  # 0.086 <= 0.15


def test_mv_gate_stops_on_missing_level_shifter(mv_project: Project, mv_dir: Path) -> None:
    """A floorplan MV check with violations must STOP the gate (block progress)."""
    run_dir, manifest, _ = generate_run(mv_project, "floorplan")
    (run_dir / "reports" / "mv_check.rpt").write_text(
        "Report : check_mv_design\n"
        "----------- Isolation cell rule -----------\n"
        "Warning: The isolation cell 'pd_sw/ISO' is not associated with any "
        "isolation strategies. (MV-071)\n"
        "Information: Total 2 MV-071 violations. (MV-080)\n"
    )
    result = ingest_run(mv_project, run_dir)
    assert result.metrics["mv_violations"] == 2
    assert result.status == "stop"
    failed = [g for g in result.gates if g.passed is False]
    assert [g.id for g in failed] == ["mv_clean"]
    assert any("fix_mv_design" in s or "UPF" in s for s in result.suggestions)


def test_route_drc_violation_stops(mv_project: Project, mv_dir: Path) -> None:
    run_dir, manifest, _ = generate_run(mv_project, "route")
    (run_dir / "reports" / "route_drc.rpt").write_text(
        "Report : check_routes\nShorts : 3\nTotal violations : 3\n"
    )
    result = ingest_run(mv_project, run_dir)
    assert result.metrics["drc_violations"] == 3
    assert result.status == "stop"


# --------------------------------------------------------------------------- #
# Pipeline order via the API
# --------------------------------------------------------------------------- #
def test_pipeline_order_in_summary(mv_dir: Path) -> None:
    client = TestClient(create_app(mv_dir))
    data = client.get("/api/summary").json()
    stages = [s["stage"] for s in data["stages"]]
    assert stages == STAGES  # synthesis -> floorplan -> place -> cts -> route
    assert all(s["tool"] == "fusioncompiler" for s in data["stages"])


def test_mv_project_validates_clean(mv_dir: Path) -> None:
    assert Project(mv_dir).validate() == []

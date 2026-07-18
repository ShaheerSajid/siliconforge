"""MMMC corners + PVT/UPF configuration + per-stage reporting fixes (increment 7).

Covers: structured foreach rendering, when-list AND guards, the mmmc.* binding
namespace, corner-name/SDC/UPF validation, `sf tech scan` filename parsing,
gate applies-skip, and clean_pattern metrics.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from siliconforge.core import Project
from siliconforge.core.binding import _mmmc_namespace, bind_slots
from siliconforge.core.errors import BindError
from siliconforge.core.gates import evaluate_knowledge
from siliconforge.core.metrics import extract_metrics
from siliconforge.core.models import (
    CommandSpec,
    GateSpec,
    Knowledge,
    MetricSpec,
    ProjectDef,
)
from siliconforge.core.render import _render_command
from siliconforge.core.techscan import draft_yaml, parse_lib_name, scan_lib_dir

REPO = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# Structured foreach + when-list rendering
# --------------------------------------------------------------------------- #
def test_foreach_dict_elements_expose_item_keys() -> None:
    cspec = CommandSpec(
        cmd="create_library_set",
        args=["-name", "ls_{item.name}", "-timing", "{item.timing_libs}"],
        foreach="corners",
    )
    slots = {"corners": [
        {"name": "ss", "timing_libs": ["/lib/ss.lib"]},
        {"name": "ff", "timing_libs": ["/lib/ff1.lib", "/lib/ff2.lib"]},
    ]}
    lines = _render_command(cspec, slots, "tcl_braces", "test")
    assert lines == [
        "create_library_set -name ls_ss -timing {/lib/ss.lib}",
        "create_library_set -name ls_ff -timing {/lib/ff1.lib /lib/ff2.lib}",
    ]


def test_foreach_scalar_elements_unchanged() -> None:
    cspec = CommandSpec(cmd="create_voltage_area", args=["-name", "{item}"], foreach="vas")
    lines = _render_command(cspec, {"vas": ["PD_A", "PD_B"]}, "tcl_braces", "test")
    assert lines == ["create_voltage_area -name PD_A", "create_voltage_area -name PD_B"]


def test_when_list_is_and_semantics() -> None:
    cspec = CommandSpec(cmd="x", when=["{a}", "!{b}"])
    assert _render_command(cspec, {"a": "1", "b": None}, "tcl_braces", "t") == ["x"]
    assert _render_command(cspec, {"a": "1", "b": "1"}, "tcl_braces", "t") == []
    assert _render_command(cspec, {"a": None, "b": None}, "tcl_braces", "t") == []


# --------------------------------------------------------------------------- #
# mmmc.* binding namespace
# --------------------------------------------------------------------------- #
def _design(**kw) -> ProjectDef:
    base = {
        "design": {"name": "d", "top": "t", "rtl_files": ["t.sv"], "sdc_files": ["t.sdc"]},
        "vars": {"PDK": "/pdk"},
        "libraries": [
            {"name": "tt", "timing_libs": ["${PDK}/lib/tt.lib"]},
            {"name": "ss", "pvt": {"process": "ss", "voltage": 0.72, "temp": 125},
             "timing_libs": ["${PDK}/lib/ss.lib"], "qrc_tech": "${PDK}/qrc/cworst"},
            {"name": "ff", "pvt": {"process": "ff", "voltage": 0.88, "temp": -40},
             "timing_libs": ["${PDK}/lib/ff.lib"], "qrc_tech": "${PDK}/qrc/cbest"},
        ],
    }
    base.update(kw)
    return ProjectDef.model_validate(base)


def test_mmmc_namespace_builds_corners_and_views() -> None:
    ns = _mmmc_namespace(_design(corners={"setup": ["ss"], "hold": ["ff"]}))
    assert [c["name"] for c in ns["mmmc.corners"]] == ["ss", "ff"]
    assert ns["mmmc.corners"][0]["timing_libs"] == ["/pdk/lib/ss.lib"]  # ${PDK} expanded
    assert ns["mmmc.corners"][0]["checks"] == "setup"
    assert ns["mmmc.setup_views"] == ["view_ss"]
    assert ns["mmmc.hold_views"] == ["view_ff"]
    assert ns["mmmc.has_qrc"]  # both corners carry qrc decks


def test_mmmc_shared_corner_listed_once_with_both_checks() -> None:
    ns = _mmmc_namespace(_design(corners={"setup": ["ss"], "hold": ["ss"]}))
    assert len(ns["mmmc.corners"]) == 1
    assert ns["mmmc.corners"][0]["checks"] == "setup hold"


def test_mmmc_no_qrc_flag() -> None:
    d = _design(corners={"setup": ["tt"]})  # tt has no qrc_tech
    assert _mmmc_namespace(d)["mmmc.has_qrc"] is None


def test_mmmc_unknown_corner_is_friendly() -> None:
    with pytest.raises(BindError, match="unknown corner 'wc'"):
        _mmmc_namespace(_design(corners={"setup": ["wc"]}))


def test_no_corners_means_namespace_empty() -> None:
    ns = _mmmc_namespace(_design())
    assert ns["mmmc.corners"] is None and ns["mmmc.setup_views"] is None


# --------------------------------------------------------------------------- #
# End-to-end render through the real flows/tools (counter22 example)
# --------------------------------------------------------------------------- #
def test_counter22_floorplan_renders_mmmc() -> None:
    project = Project(REPO / "examples" / "counter22")
    flow = project.flow("floorplan")
    from siliconforge.core import preview_stage

    script = preview_stage(project, "floorplan")["script"]
    assert "create_library_set -name ls_ss_0p72v_125c" in script
    assert "create_analysis_view -name view_ff_0p88v_m40c" in script
    assert "init_design -setup {view_ss_0p72v_125c} -hold {view_ff_0p88v_m40c}" in script
    # Single-corner commands must NOT render in MMMC mode.
    assert "-name ls_tc" not in script and "-name rc_typ" not in script
    # Slot map carries the structured corners for the manifest/audit trail.
    slots = bind_slots(project, flow, project.design.flow["floorplan"])
    assert [c["name"] for c in slots["corners"]] == ["ss_0p72v_125c", "ff_0p88v_m40c"]


def test_counter65_floorplan_still_single_corner() -> None:
    project = Project(REPO / "examples" / "counter65")
    from siliconforge.core import preview_stage

    script = preview_stage(project, "floorplan")["script"]
    assert "create_library_set -name ls_tc" in script
    assert "view_tc" in script and "mmmc" not in script.lower()


# --------------------------------------------------------------------------- #
# Validation: corners, SDC requirement, UPF voltages
# --------------------------------------------------------------------------- #
def _write_min_project(tmp_path: Path, design: dict) -> Project:
    (tmp_path / "design.yaml").write_text(yaml.safe_dump(design))
    return Project(tmp_path)


def test_validate_flags_unknown_corner_and_missing_sdc(tmp_path: Path) -> None:
    p = _write_min_project(tmp_path, {
        "design": {"name": "d", "top": "t", "rtl_files": ["t.sv"]},  # no sdc
        "libraries": [{"name": "tt", "timing_libs": ["tt.lib"]}],
        "corners": {"setup": ["nope"]},
    })
    msgs = [i.message for i in p.validate() if i.level == "error"]
    assert any("unknown corner 'nope'" in m for m in msgs)
    assert any("need timing intent" in m for m in msgs)


def test_validate_flags_upf_voltage_mismatch(tmp_path: Path) -> None:
    p = _write_min_project(tmp_path, {
        "design": {"name": "d", "top": "t", "rtl_files": ["t.sv"], "sdc_files": ["t.sdc"]},
        "libraries": [
            {"name": "ss", "pvt": {"process": "ss", "voltage": 0.72, "temp": 125},
             "timing_libs": ["ss.lib"]},
        ],
        "corners": {"setup": ["ss"]},
        "upf": {"domains": {"PD_TOP": 0.8}},  # no 0.72 supply anywhere
    })
    warnings = [i.message for i in p.validate() if i.level == "warning"]
    assert any("no UPF domain supply matches" in m for m in warnings)


def test_validate_upf_voltage_match_is_quiet(tmp_path: Path) -> None:
    p = _write_min_project(tmp_path, {
        "design": {"name": "d", "top": "t", "rtl_files": ["t.sv"], "sdc_files": ["t.sdc"]},
        "libraries": [
            {"name": "ss", "pvt": {"process": "ss", "voltage": 0.72, "temp": 125},
             "timing_libs": ["ss.lib"]},
        ],
        "corners": {"setup": ["ss"]},
        "upf": {"domains": {"PD_SW": 0.72}},
    })
    assert not [i for i in p.validate() if "UPF domain supply" in i.message]


# --------------------------------------------------------------------------- #
# sf tech scan (filename PVT parsing)
# --------------------------------------------------------------------------- #
def test_parse_lib_name_real_tsmc_names() -> None:
    info = parse_lib_name("tcbn22ullbwp30p140ssg0p72vm40c.lib")
    assert info == {"family": "tcbn22ullbwp30p140", "process": "ssg",
                    "voltage": 0.72, "temp": -40.0, "flavor": None}
    assert parse_lib_name("tcbn22ullbwp30p140tt0p8v25c_hm.lib")["flavor"] == "hm"
    assert parse_lib_name("tcbn65gplustc.lib") is None  # 65nm short names: not drafted


def test_scan_groups_multi_vt_and_skips_flavors(tmp_path: Path) -> None:
    for name in ("fam30p140ssg0p72v125c.lib", "famhvt30p140ssg0p72v125c.lib",
                 "fam30p140tt0p8v25c.lib", "fam30p140tt0p8v25c_hm.lib", "weird.lib"):
        (tmp_path / name).write_text("")
    corners, leftovers = scan_lib_dir(tmp_path)
    by_name = {c.name: c for c in corners}
    # Two families at the same PVT point -> ONE corner, multi-Vt lib group.
    assert len(by_name["ssg_0p72v_125c"].timing_libs) == 2
    assert len(by_name["tt_0p8v_25c"].timing_libs) == 1
    assert set(leftovers) == {"fam30p140tt0p8v25c_hm.lib", "weird.lib"}
    text = draft_yaml(corners, leftovers)
    assert "pvt: { process: ssg, voltage: 0.72, temp: 125 }" in text


# --------------------------------------------------------------------------- #
# Gate applies-skip + clean_pattern metrics (Part A engine)
# --------------------------------------------------------------------------- #
def test_gate_applies_skips_when_input_empty() -> None:
    know = Knowledge(gates=[GateSpec(id="mv", metric="mv_violations", check="== 0",
                                     on_fail="stop", applies="upf_files")])
    # Applicable input empty -> gate absent entirely, status pass.
    r = evaluate_knowledge(know, {}, inputs={"upf_files": []})
    assert r.gates == [] and r.status == "pass"
    # Input present -> gate evaluates (and here has no data -> incomplete).
    r = evaluate_knowledge(know, {}, inputs={"upf_files": ["x.upf"]})
    assert len(r.gates) == 1 and r.status == "incomplete"
    # Old manifest (no key) -> never silently skip.
    r = evaluate_knowledge(know, {}, inputs={})
    assert len(r.gates) == 1


def test_clean_pattern_maps_wordy_clean_to_zero(tmp_path: Path) -> None:
    rpt = tmp_path / "pg.rpt"
    rpt.write_text("Begin Summary\n    Found no problems or warnings.\nEnd Summary\n")
    spec = MetricSpec.model_validate({
        "from": "rpt.pg", "pattern": r"Found (\d+) problem",
        "clean_pattern": "Found no problems",
    })
    metrics, missing = extract_metrics({"pg": spec}, {"rpt.pg": rpt})
    assert metrics["pg"] == 0.0 and missing == []
    rpt.write_text("Found 3 problems and 1 warning.\n")
    metrics, _ = extract_metrics({"pg": spec}, {"rpt.pg": rpt})
    assert metrics["pg"] == 3.0

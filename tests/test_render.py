"""Golden checks: the same design renders correct, idiomatic scripts per tool,
and mapping edits change exactly the intended command."""

from __future__ import annotations

import pytest

from siliconforge.core import Project, RenderError, bind_slots, render_script, resolve_choice
from siliconforge.core.models import CommandSpec


def _script(project: Project, tool_id: str, overrides: dict | None = None) -> str:
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", tool_id, None)
    slots = bind_slots(project, flow, choice, overrides or {})
    return render_script(project.tool(tool_id), flow, slots)


def test_genus_script_structure(project: Project) -> None:
    script = _script(project, "genus")
    # Vendor-correct commands, in flow group order.
    expected_in_order = [
        "set_db init_lib_search_path {/pdks/example/lib}",  # ${PDK} expanded
        "set_db library {typical.lib}",
        "read_hdl -sv {rtl/counter.sv}",
        "elaborate counter",
        "read_sdc constraints/counter.sdc",
        "syn_generic",
        "syn_map",
        "syn_opt",
        "report_timing -max_paths 20 > reports/timing.rpt",  # design.yaml override
        "write_hdl > outputs/counter.mapped.v",
        "exit",
    ]
    pos = -1
    for line in expected_in_order:
        idx = script.find(line)
        assert idx > pos, f"missing or misordered: {line}"
        pos = idx


def test_dc_script_structure(project: Project) -> None:
    script = _script(project, "dc")
    assert "analyze -format sverilog {rtl/counter.sv}" in script
    assert "compile_ultra" in script
    assert "write -format verilog -hierarchy -output outputs/counter.mapped.v" in script
    # And no Genus-isms leak in.
    assert "read_hdl" not in script
    assert "syn_generic" not in script


def test_same_intent_both_tools(project: Project) -> None:
    """Portability: both tools consume the same slots, produce the same products."""
    genus, dc = _script(project, "genus"), _script(project, "dc")
    for script in (genus, dc):
        assert "reports/timing.rpt" in script
        assert "outputs/counter.mapped.v" in script
        assert "read_sdc constraints/counter.sdc" in script  # SDC is the portable layer


def test_recipe_and_overrides_priority(project: Project) -> None:
    # timing_closure recipe: effort high, max_paths 50 — but design.yaml
    # override (max_paths 20) outranks the recipe.
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", "timing_closure")
    slots = bind_slots(project, flow, choice, {})
    assert slots["effort"] == "high"
    assert slots["max_paths"] == 20
    # Per-call override outranks everything.
    slots = bind_slots(project, flow, choice, {"max_paths": 99})
    assert slots["max_paths"] == 99


def test_mapping_edit_changes_only_that_command(project: Project) -> None:
    """The user adds an argument to one command — nothing else may change.

    '{{...}}' escapes literal Tcl braces so they don't read as slot references.
    """
    before = _script(project, "genus")
    tool = project.tool("genus")
    read_cmd = tool.stages["synthesis"].groups["read"][0]
    read_cmd.args.insert(0, "-define {{SYNTHESIS}}")
    after = _script(project, "genus")

    diff = [
        (b, a)
        for b, a in zip(before.splitlines(), after.splitlines())
        if b != a
    ]
    assert diff == [
        ("read_hdl -sv {rtl/counter.sv}", "read_hdl -define {SYNTHESIS} -sv {rtl/counter.sv}")
    ]


def test_unknown_slot_error_teaches_the_escape(project: Project) -> None:
    tool = project.tool("genus")
    tool.stages["synthesis"].groups["read"][0].args.insert(0, "{TYPO}")
    with pytest.raises(RenderError, match=r"literal Tcl braces"):
        _script(project, "genus")


def test_when_guard_skips_empty_slots(project: Project) -> None:
    # include_dirs is empty in the example design -> guarded command absent.
    assert "init_hdl_search_path" not in _script(project, "genus")


def test_disabled_command_is_omitted(project: Project) -> None:
    tool = project.tool("genus")
    tool.stages["synthesis"].groups["report"][1].enabled = False  # report_area
    assert "report_area" not in _script(project, "genus")


def test_raw_escape_hatch_anchors(project: Project) -> None:
    from siliconforge.core.models import RawBlock

    tool = project.tool("genus")
    tool.stages["synthesis"].raw.append(
        RawBlock(before="compile", lines=["set_db syn_global_effort extreme"])
    )
    script = _script(project, "genus")
    assert script.index("syn_global_effort") < script.index("syn_generic")


def test_list_slot_cannot_embed_in_mixed_arg(project: Project) -> None:
    tool = project.tool("genus")
    tool.stages["synthesis"].groups["read"].insert(
        0, CommandSpec(cmd="puts", args=["files={rtl_files}!"])
    )
    with pytest.raises(RenderError, match="cannot be embedded"):
        _script(project, "genus")

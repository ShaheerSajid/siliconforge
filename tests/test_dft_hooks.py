"""Configurable DFT/scan and project Tcl hooks (render-level, no tools)."""

from __future__ import annotations

import pytest

from siliconforge.core import (
    Project,
    bind_slots,
    render_script,
    resolve_choice,
    stage_hooks,
)
from siliconforge.core.models import HookSpec


def _synth(project: Project, hooks=None) -> str:
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", None)
    slots = bind_slots(project, flow, choice, {})
    return render_script(project.tool("genus"), flow, slots, hooks=hooks or [])


# --------------------------------------------------------------------------- #
# DFT toggle (design-wide) + when: "!{slot}" negation
# --------------------------------------------------------------------------- #
def test_dft_off_maps_plain_flops(project: Project) -> None:
    # examples/counter has no dft block -> dft.enable defaults False.
    s = _synth(project)
    assert "set_db use_scan_seqs_for_non_dft false" in s  # the negated-guard command
    for scan_cmd in ("dft_scan_style", "define_shift_enable", "connect_scan_chains", "write_scandef"):
        assert scan_cmd not in s


def test_dft_on_stitches_scan(project: Project) -> None:
    project.design.dft.enable = True
    s = _synth(project)
    assert "set_db dft_scan_style muxed_scan" in s
    assert "define_shift_enable -name SE -active high -create_port scan_en" in s
    # Real DFT: map plain flops (scan pins free), then convert + stitch chains.
    assert "set_db use_scan_seqs_for_non_dft false" in s
    assert "check_dft_rules" in s
    assert "convert_to_scan" in s
    assert "connect_scan_chains -auto_create_chains" in s
    assert "write_scandef >" in s


def test_dft_scan_enable_port_is_configurable(project: Project) -> None:
    project.design.dft.enable = True
    project.design.dft.scan_enable_port = "my_scan_en"
    assert "-create_port my_scan_en" in _synth(project)


# --------------------------------------------------------------------------- #
# Hooks: anchor before/after a group OR a command id, with slot substitution
# --------------------------------------------------------------------------- #
def test_hook_before_command_id_substitutes_slots(project: Project) -> None:
    hooks = [HookSpec(stage="synthesis", tool="genus", before="read_rtl", lines=["# hi {top}"])]
    lines = _synth(project, hooks).splitlines()
    i = next(k for k, l in enumerate(lines) if l == "# hi counter")  # {top} -> counter
    assert lines[i + 1].startswith("read_hdl")  # injected immediately before the command


def test_hook_after_group(project: Project) -> None:
    hooks = [HookSpec(stage="synthesis", tool="genus", after="compile", lines=["puts DONE_COMPILE"])]
    s = _synth(project, hooks)
    assert "puts DONE_COMPILE" in s
    assert s.index("puts DONE_COMPILE") > s.index("syn_opt")  # after the compile group


def test_hook_unresolved_anchor_is_flagged(project: Project) -> None:
    hooks = [HookSpec(stage="synthesis", tool="genus", before="does_not_exist", lines=["x"])]
    s = _synth(project, hooks)
    assert "hook anchor 'before:does_not_exist' matched no group or command id" in s


def test_hook_unknown_slot_errors(project: Project) -> None:
    from siliconforge.core import RenderError

    hooks = [HookSpec(stage="synthesis", tool="genus", after="compile", lines=["# {nope}"])]
    with pytest.raises(RenderError, match="unknown slot"):
        _synth(project, hooks)


def test_stage_hooks_filters_by_stage_and_tool(project: Project) -> None:
    project.design.hooks = [
        HookSpec(stage="synthesis", tool="dc", after="compile", lines=["# dc only"]),
        HookSpec(stage="floorplan", after="init", lines=["# fp only"]),
        HookSpec(stage="synthesis", after="compile", lines=["# any tool"]),
    ]
    picked = stage_hooks(project, "synthesis", "genus")
    text = "\n".join(l for h in picked for l in h.lines)
    assert "# any tool" in text  # tool=None applies
    assert "# dc only" not in text  # different tool
    assert "# fp only" not in text  # different stage

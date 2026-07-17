"""Schema + cross-file validation: friendly errors are a product feature."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from siliconforge.core import BindError, LoadError, Project, bind_slots, resolve_choice
from siliconforge.core.models import DecisionSpec, GateSpec, ToolDef


def test_example_project_is_clean(project: Project) -> None:
    assert project.validate() == []


def test_unknown_slot_in_tool_is_reported(project: Project, example_dir: Path) -> None:
    # A project-local tool that references a slot no flow defines.
    bad = {
        "tool": "badtool",
        "display_name": "Bad Tool",
        "stages": {"synthesis": {"groups": {"read": [{"cmd": "read_x", "args": ["{nope}"]}]}}},
    }
    tools_dir = example_dir / "tools"
    tools_dir.mkdir()
    (tools_dir / "badtool.yaml").write_text(yaml.safe_dump(bad))
    issues = Project(example_dir).validate()
    assert any("unknown slot '{nope}'" in i.message for i in issues if i.level == "error")


def test_unknown_group_in_tool_is_reported(example_dir: Path) -> None:
    bad = {
        "tool": "badtool",
        "display_name": "Bad Tool",
        "stages": {"synthesis": {"groups": {"place": [{"cmd": "x"}]}}},
    }
    (example_dir / "tools").mkdir()
    (example_dir / "tools" / "badtool.yaml").write_text(yaml.safe_dump(bad))
    issues = Project(example_dir).validate()
    assert any("group 'place'" in i.message for i in issues if i.level == "error")


def test_typo_in_yaml_key_fails_loudly(example_dir: Path) -> None:
    design = yaml.safe_load((example_dir / "design.yaml").read_text())
    design["designn"] = {"oops": True}  # typo'd top-level key
    (example_dir / "design.yaml").write_text(yaml.safe_dump(design))
    with pytest.raises(LoadError, match="designn"):
        Project(example_dir)


def test_gate_check_grammar_rejected_at_load() -> None:
    with pytest.raises(ValueError, match="check must look like"):
        GateSpec(id="g", metric="m", check="is fine")


def test_decision_when_grammar_rejected_at_load() -> None:
    with pytest.raises(ValueError, match="when must look like"):
        DecisionSpec(when="worst_slack_ns is bad", suggest="fix it")


def test_metric_pattern_must_have_capture_group() -> None:
    with pytest.raises(ValueError, match="capture group"):
        ToolDef.model_validate(
            {
                "tool": "t",
                "display_name": "T",
                "metrics": {"m": {"from": "rpt.timing", "pattern": "no group here"}},
            }
        )


def test_missing_required_values_listed_together(project: Project) -> None:
    # timing_libs is no longer required (Fusion Compiler uses NDM), so aggregate
    # over two still-required inputs instead.
    project.design.design.rtl_files = []
    project.design.design.top = ""
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", None)
    with pytest.raises(BindError) as err:
        bind_slots(project, flow, choice, {})
    message = str(err.value)
    assert "rtl_files" in message and "top" in message  # one aggregated report


def test_unknown_override_names_valid_params(project: Project) -> None:
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", None)
    with pytest.raises(BindError, match="effort"):
        bind_slots(project, flow, choice, {"efort": "high"})


def test_enum_param_rejects_bad_value(project: Project) -> None:
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", None)
    with pytest.raises(BindError, match="must be one of"):
        bind_slots(project, flow, choice, {"effort": "turbo"})


def test_undefined_var_is_friendly(project: Project) -> None:
    project.design.libraries[0].search_paths = ["${NOPE}/lib"]
    flow = project.flow("synthesis")
    choice = resolve_choice(project, "synthesis", "genus", None)
    with pytest.raises(BindError, match="add it under 'vars:'"):
        bind_slots(project, flow, choice, {})

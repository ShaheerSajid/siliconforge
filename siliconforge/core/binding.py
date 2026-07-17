"""Parameter binding: fill a flow's slots with concrete values.

Resolution priority (highest wins):
    per-call overrides  >  design.yaml stage overrides  >  recipe  >  flow default

``${VAR}`` references expand from the project's ``vars``. Missing *required*
slots produce one aggregated, human-readable error listing everything that is
missing — a junior-facing feature, not an afterthought.
"""

from __future__ import annotations

import re
from typing import Any

from .errors import BindError
from .loader import Project
from .models import FlowDef, ParamSpec, SlotValue, StageChoice

_VAR_RE = re.compile(r"\$\{([A-Za-z_]\w*)\}")
_SLOT_RE = re.compile(r"\{([A-Za-z_][\w.]*)\}")


def expand_vars(value: SlotValue, variables: dict[str, str]) -> SlotValue:
    """Expand ``${VAR}`` in strings (and each element of string lists)."""

    def one(s: str) -> str:
        def repl(m: re.Match) -> str:
            name = m.group(1)
            if name not in variables:
                raise BindError(
                    f"undefined variable '${{{name}}}' — add it under 'vars:' in design.yaml"
                )
            return variables[name]

        return _VAR_RE.sub(repl, s)

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [one(v) for v in value]
    return value


def _dotted_lookup(root: Any, path: str) -> Any:
    """Resolve 'design.top' or 'design.libraries[0].timing_libs' style paths."""
    current = root
    for part in path.split("."):
        m = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", part)
        if not m:
            raise BindError(f"cannot parse input path segment '{part}' in '{path}'")
        attr, index = m.group(1), m.group(2)
        if isinstance(current, dict):
            if attr not in current:
                raise BindError(f"input path '{path}': no field '{attr}'")
            current = current[attr]
        else:
            if not hasattr(current, attr):
                raise BindError(f"input path '{path}': no field '{attr}'")
            current = getattr(current, attr)
        if index is not None:
            i = int(index)
            if not isinstance(current, list) or i >= len(current):
                raise BindError(f"input path '{path}': index [{i}] out of range")
            current = current[i]
    return current


def _coerce(name: str, spec: ParamSpec, value: SlotValue) -> SlotValue:
    """Coerce and validate a param value against its declared type."""
    if value is None:
        return None
    try:
        if spec.type == "int":
            return int(value)  # type: ignore[arg-type]
        if spec.type == "float":
            return float(value)  # type: ignore[arg-type]
        if spec.type == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.lower() in ("true", "false"):
                return value.lower() == "true"
            raise ValueError("expected true/false")
        if spec.type == "list":
            if isinstance(value, list):
                return value
            raise ValueError("expected a list")
        if spec.type == "enum":
            sval = str(value)
            assert spec.values is not None
            if sval not in spec.values:
                raise ValueError(f"must be one of: {', '.join(spec.values)}")
            return sval
        return str(value)
    except (TypeError, ValueError) as e:
        raise BindError(f"param '{name}': invalid value {value!r} — {e}")


def bind_slots(
    project: Project,
    flow: FlowDef,
    choice: StageChoice,
    overrides: dict[str, SlotValue] | None = None,
) -> dict[str, SlotValue]:
    """Produce the full slot map for one stage run."""
    overrides = overrides or {}
    variables = project.design.vars
    slots: dict[str, SlotValue] = {}
    missing: list[str] = []

    # 1. Inputs — fed from the design (stage handoff contract).
    for name, ispec in flow.inputs.items():
        try:
            value = _dotted_lookup(project.design, ispec.from_)
        except BindError:
            value = None
        value = expand_vars(value, variables)
        if ispec.required and not value:
            missing.append(f"input '{name}' (from {ispec.from_} — set it in design.yaml)")
        slots[name] = value

    # 2. Params — default < recipe < design overrides < per-call overrides.
    recipe_params: dict[str, SlotValue] = {}
    if choice.recipe:
        recipe_params = project.recipe(flow.stage, choice.recipe).params
    for name, pspec in flow.params.items():
        value = pspec.default
        for layer in (recipe_params, choice.overrides, overrides):
            if name in layer:
                value = layer[name]
        value = _coerce(name, pspec, expand_vars(value, variables))
        if pspec.required and value in (None, "", []):
            missing.append(f"param '{name}'" + (f" — {pspec.doc}" if pspec.doc else ""))
        slots[name] = value

    unknown = [k for k in overrides if k not in flow.params]
    if unknown:
        raise BindError(
            f"unknown param override(s): {', '.join(sorted(unknown))} "
            f"(stage '{flow.stage}' params: {', '.join(flow.params) or '(none)'})"
        )
    if missing:
        raise BindError(
            f"stage '{flow.stage}' is missing required values:\n  - " + "\n  - ".join(missing)
        )

    # 3. Report/output paths — defaults may reference already-bound slots.
    def fill(template: str) -> str:
        def repl(m: re.Match) -> str:
            token = m.group(1)
            if token not in slots or slots[token] is None:
                raise BindError(
                    f"path template '{template}' references unbound slot '{{{token}}}'"
                )
            return str(slots[token])

        return _SLOT_RE.sub(repl, str(expand_vars(template, variables)))

    for spec in flow.reports.values():
        slots[spec.slot] = fill(spec.default)
    for spec in flow.outputs.values():
        slots[spec.slot] = fill(spec.default)

    return slots

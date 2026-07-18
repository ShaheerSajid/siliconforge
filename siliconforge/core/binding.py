"""Parameter binding: fill a flow's slots with concrete values.

Resolution priority (highest wins):
    per-call overrides  >  design.yaml stage overrides  >  recipe  >  flow default

``${VAR}`` references expand from the project's ``vars``. Missing *required*
slots produce one aggregated, human-readable error listing everything that is
missing — a junior-facing feature, not an afterthought.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .errors import BindError
from .util import SLOT_RE as _SLOT_RE
from .loader import Project
from .models import FlowDef, ParamSpec, SlotValue, StageChoice

_VAR_RE = re.compile(r"\$\{([A-Za-z_]\w*)\}")

# Design inputs that name files/dirs on disk. When a run executes, its cwd is the
# run directory, so these must be resolved to absolute paths (relative to the
# project root) or the tool won't find them. Basename-style ``timing_libs`` are
# deliberately excluded — they resolve via the library search path.
_PATH_INPUT_RE = re.compile(
    r"^design\.(rtl_files|sdc_files|include_dirs|upf_files)$"
    r"|^libraries\[\d+\]\.(search_paths|tech_lef|lef_files|qrc_tech"
    r"|ndm_ref_libs|tech_file|tluplus_max|tluplus_min|tluplus_map)$"
)


def _absolutize(value: SlotValue, root: Path) -> SlotValue:
    """Make relative path(s) absolute against the project root; leave the rest."""

    def one(p: SlotValue) -> SlotValue:
        if isinstance(p, str) and p and not os.path.isabs(p):
            return os.path.join(str(root), p)
        return p

    if isinstance(value, list):
        return [one(v) for v in value]
    return one(value)


def expand_vars(value: SlotValue, variables: dict[str, str]) -> SlotValue:
    """Expand ``${VAR}`` in strings (and each element of string lists).

    Iterates to a fixed point so a var may reference another var; a reference
    cycle is reported instead of looping forever.
    """

    def one(s: str) -> str:
        def repl(m: re.Match) -> str:
            name = m.group(1)
            if name not in variables:
                raise BindError(
                    f"undefined variable '${{{name}}}' — add it under 'vars:' in design.yaml"
                )
            return variables[name]

        for _ in range(10):
            expanded = _VAR_RE.sub(repl, s)
            if expanded == s:
                return s
            s = expanded
        raise BindError(f"variable expansion did not settle (cycle?) in {s!r}")

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [one(v) for v in value]
    return value


class UnknownInputPath(BindError):
    """A ``from:`` path that can never resolve (schema typo), as opposed to a
    value that is merely absent in this project (missing var, empty list)."""


def _dotted_lookup(root: Any, path: str) -> Any:
    """Resolve 'design.top' or 'design.libraries[0].timing_libs' style paths.

    Raises :class:`UnknownInputPath` for structural typos (a field the schema
    does not have) and plain :class:`BindError` for data that is legitimately
    absent here (missing dict key, index past the end of a list).
    """
    current = root
    for part in path.split("."):
        m = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", part)
        if not m:
            raise UnknownInputPath(f"cannot parse input path segment '{part}' in '{path}'")
        attr, index = m.group(1), m.group(2)
        if isinstance(current, dict):
            if attr not in current:
                raise BindError(f"input path '{path}': no key '{attr}'")
            current = current[attr]
        else:
            if not hasattr(current, attr):
                raise UnknownInputPath(
                    f"input path '{path}': the schema has no field '{attr}' — "
                    f"fix the 'from:' in the flow definition"
                )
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


def _mmmc_namespace(design) -> dict[str, SlotValue]:
    """Computed ``mmmc.*`` input values from the design's corner activation.

    ``design.corners`` maps check type -> active corner names from the library
    catalog. Empty -> everything here is empty/None and single-corner commands
    (guarded ``when: "!{corners}"``) render instead.

    - ``mmmc.corners``: list of dicts {name, timing_libs, qrc_tech, checks} —
      one per DISTINCT active corner (a corner used for both setup and hold
      appears once, checks="setup hold").
    - ``mmmc.setup_views`` / ``mmmc.hold_views``: analysis-view names
      (``view_<corner>``) for set_analysis_view.
    - ``mmmc.has_qrc``: truthy when every active corner carries a qrc_tech —
      lets the tool mapping pick the -qx_tech_file or LEF-based RC variant.
    """
    active = design.corners or {}
    if not active:
        return {"mmmc.corners": None, "mmmc.setup_views": None,
                "mmmc.hold_views": None, "mmmc.has_qrc": None}
    catalog = {lib.name: lib for lib in design.libraries}
    order: list[str] = []  # distinct corners, first-use order
    checks: dict[str, list[str]] = {}
    for check, names in active.items():
        for n in names:
            if n not in catalog:
                known = ", ".join(catalog) or "(none)"
                raise BindError(
                    f"corners.{check}: unknown corner '{n}' — the library catalog has: {known}"
                )
            if n not in order:
                order.append(n)
            checks.setdefault(n, []).append(check)
    corners: list[dict] = []
    for n in order:
        lib = catalog[n]
        # expand_vars only walks str / list[str] slots — dict elements must be
        # expanded here or ${PDK} would leak into the script verbatim.
        corners.append({
            "name": n,
            "timing_libs": expand_vars(lib.timing_libs, design.vars),
            "qrc_tech": expand_vars(lib.qrc_tech, design.vars) or "",
            "checks": " ".join(checks[n]),
        })
    return {
        "mmmc.corners": corners,
        "mmmc.setup_views": [f"view_{n}" for n in active.get("setup", [])],
        "mmmc.hold_views": [f"view_{n}" for n in active.get("hold", [])],
        "mmmc.has_qrc": all(c["qrc_tech"] for c in corners) or None,
    }


def bind_slots(
    project: Project,
    flow: FlowDef,
    choice: StageChoice,
    overrides: dict[str, SlotValue] | None = None,
    resolve_paths: bool = False,
    prev_outputs: dict[str, SlotValue] | None = None,
) -> dict[str, SlotValue]:
    """Produce the full slot map for one stage run.

    ``resolve_paths`` absolutizes design input file paths against the project root
    — used by ``generate_run`` so the emitted script works from the run directory.
    Preview leaves them relative (illustrative).

    ``prev_outputs`` feeds ``from: prev.<slot>`` inputs (stage handoff): the
    (already-absolute) output paths of the preceding stage's run, keyed by output
    slot (e.g. ``out.netlist``, ``out.db``). ``None`` -> such inputs resolve empty.
    """
    overrides = overrides or {}
    prev_outputs = prev_outputs or {}
    design = project.resolved_design  # tech/<pdk>/tech.yaml merged in (vars, libraries)
    variables = design.vars
    slots: dict[str, SlotValue] = {}
    missing: list[str] = []

    mmmc = _mmmc_namespace(design)

    # 1. Inputs — fed from the design, handed off from the previous stage, or
    #    computed (mmmc.* corner activation).
    for name, ispec in flow.inputs.items():
        if ispec.from_.startswith("prev."):
            # Stage handoff: value is the prior run's output (already absolute).
            value = prev_outputs.get(ispec.from_[len("prev.") :])
        elif ispec.from_.startswith("mmmc."):
            if ispec.from_ not in mmmc:
                raise BindError(
                    f"input '{name}': unknown computed value '{ispec.from_}' "
                    f"(have: {', '.join(sorted(mmmc))})"
                )
            value = mmmc[ispec.from_]
        else:
            try:
                value = _dotted_lookup(design, ispec.from_)
            except UnknownInputPath:
                raise  # schema typo in the flow's 'from:' — never mask it
            except BindError:
                value = None  # legitimately absent in this project
            value = expand_vars(value, variables)
            if resolve_paths and value and _PATH_INPUT_RE.match(ispec.from_):
                value = _absolutize(value, project.root)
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

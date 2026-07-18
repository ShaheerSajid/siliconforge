"""Script rendering: bound slots + a tool's command mapping -> runnable script.

The renderer is completely generic — it contains no knowledge of any vendor.
Everything tool-specific comes from the ToolDef data: command keywords, args,
list formatting, prologue/epilogue, and raw escape-hatch blocks. Project-level
``hooks`` inject user Tcl before/after any group or command id.
"""

from __future__ import annotations

import re

from .errors import RenderError
from .util import SLOT_RE as _SLOT_RE
from .models import CommandSpec, FlowDef, HookSpec, SlotValue, ToolDef


# Sentinels for '{{'/'}}' escapes (literal braces for Tcl) during slot parsing.
_LB, _RB = "\x00", "\x01"


def _format_value(value: SlotValue, list_style: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        joined = " ".join(str(v) for v in value)
        return "{" + joined + "}" if list_style == "tcl_braces" else joined
    return str(value)


def _truthy(value: SlotValue) -> bool:
    return bool(value)


def _restore(s: str) -> str:
    return s.replace(_LB, "{").replace(_RB, "}")


def _render_arg(arg: str, slots: dict[str, SlotValue], list_style: str, where: str) -> str:
    """An arg is a literal, exactly one ``{slot}``, or a literal with scalar slots inline.

    ``{{...}}`` renders as literal braces (Tcl needs them), never as a slot.
    """
    work = arg.replace("{{", _LB).replace("}}", _RB)
    tokens = _SLOT_RE.findall(work)

    if not tokens:
        return _restore(work)
    # Whole-arg slot reference: lists format per tool style.
    if work == "{" + tokens[0] + "}" and len(tokens) == 1:
        name = tokens[0]
        if name not in slots:
            raise RenderError(
                f"{where}: unknown slot '{{{name}}}' — for literal Tcl braces "
                f"write '{{{{{name}}}}}'"
            )
        return _format_value(slots[name], list_style)
    # Mixed literal+slot: only scalars may be embedded.
    def repl(m: re.Match) -> str:
        name = m.group(1)
        if name not in slots:
            raise RenderError(
                f"{where}: unknown slot '{{{name}}}' — for literal Tcl braces "
                f"write '{{{{{name}}}}}'"
            )
        value = slots[name]
        if isinstance(value, list):
            raise RenderError(
                f"{where}: list slot '{{{name}}}' cannot be embedded inside '{arg}' — "
                "make it the whole argument"
            )
        return _format_value(value, list_style)

    return _restore(_SLOT_RE.sub(repl, work))


def _render_line(line: str, slots: dict[str, SlotValue], list_style: str, where: str) -> str:
    """Substitute ``{slot}`` references in a full (hook) Tcl line; ``{{}}`` escapes."""
    work = line.replace("{{", _LB).replace("}}", _RB)

    def repl(m: re.Match) -> str:
        name = m.group(1)
        if name not in slots:
            raise RenderError(f"{where}: unknown slot '{{{name}}}'")
        return _format_value(slots[name], list_style)

    return _restore(_SLOT_RE.sub(repl, work))


def _render_command(
    cspec: CommandSpec, slots: dict[str, SlotValue], list_style: str, where: str
) -> list[str]:
    if not cspec.enabled:
        return []
    # All guards must pass (a list is AND semantics).
    for raw_guard in cspec.when_guards:
        guard = raw_guard.strip()
        negate = guard.startswith("!")
        if negate:
            guard = guard[1:].strip()
        m = _SLOT_RE.fullmatch(guard)
        value: SlotValue
        if m:
            name = m.group(1)
            if name not in slots:
                raise RenderError(f"{where}: 'when' references unknown slot '{{{name}}}'")
            value = slots[name]
        else:
            value = guard
        truth = _truthy(value)
        if negate:
            truth = not truth
        if not truth:
            return []

    def emit(local: dict[str, SlotValue]) -> str:
        parts = [cspec.cmd] + [
            _render_arg(str(a), local, list_style, f"{where} '{cspec.cmd}'") for a in cspec.args
        ]
        return " ".join(p for p in parts if p != "")

    if cspec.foreach is None:
        return [emit(slots)]
    # foreach: one command per element of a list slot. Scalar elements are
    # exposed as {item}; dict elements (structured lists, e.g. MMMC corners)
    # expose each key as {item.<key>} — and {item} itself resolves to the
    # element's 'name' when present.
    if cspec.foreach not in slots:
        raise RenderError(f"{where}: 'foreach' references unknown slot '{cspec.foreach}'")
    values = slots[cspec.foreach]
    if values is None:
        return []
    if not isinstance(values, list):
        raise RenderError(f"{where}: 'foreach' slot '{cspec.foreach}' is not a list")

    def locals_for(v) -> dict[str, SlotValue]:
        if isinstance(v, dict):
            item_slots = {f"item.{k}": val for k, val in v.items()}
            item_slots["item"] = v.get("name", "")
            return {**slots, **item_slots}
        return {**slots, "item": v}

    return [emit(locals_for(v)) for v in values]


def _anchor_maps(
    tool: ToolDef,
    flow: FlowDef,
    slots: dict[str, SlotValue],
    hooks: list[HookSpec],
) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]], dict[str, list[str]], list[str]]:
    """Resolve raw blocks + hooks into group/command before/after line maps.

    Returns (grp_before, grp_after, cmd_before, cmd_after, unresolved_anchor_names).
    Tool ``raw`` lines are verbatim (tool-author escape hatch); hook lines get
    slot substitution (user escape hatch).
    """
    mapping = tool.stages[flow.stage]
    groups = set(flow.group_order)
    cmd_ids = {c.id for cmds in mapping.groups.values() for c in cmds if c.id}

    grp_before: dict[str, list[str]] = {}
    grp_after: dict[str, list[str]] = {}
    cmd_before: dict[str, list[str]] = {}
    cmd_after: dict[str, list[str]] = {}
    unresolved: list[str] = []

    # Tool raw blocks are always group-anchored, verbatim.
    for raw in mapping.raw:
        kind, group = raw.anchor
        (grp_before if kind == "before" else grp_after).setdefault(group, []).extend(raw.lines)

    # Project hooks: anchor may be a group name or a command id; lines substituted.
    for hook in hooks:
        kind, point = hook.anchor
        rendered = [
            _render_line(line, slots, tool.formatting.list_style,
                         f"hook {kind}:{point}")
            for line in hook.lines
        ]
        if point in groups:
            (grp_before if kind == "before" else grp_after).setdefault(point, []).extend(rendered)
        elif point in cmd_ids:
            (cmd_before if kind == "before" else cmd_after).setdefault(point, []).extend(rendered)
        else:
            unresolved.append(f"{kind}:{point}")
    return grp_before, grp_after, cmd_before, cmd_after, unresolved


def render_script(
    tool: ToolDef,
    flow: FlowDef,
    slots: dict[str, SlotValue],
    *,
    design_name: str = "",
    run_id: str = "",
    created: str = "",
    hooks: list[HookSpec] | None = None,
) -> str:
    """Render the full stage script for one tool."""
    if flow.stage not in tool.stages:
        raise RenderError(
            f"tool '{tool.tool}' has no mapping for stage '{flow.stage}' — "
            f"add it under 'stages:' in the tool definition"
        )
    mapping = tool.stages[flow.stage]
    list_style = tool.formatting.list_style
    grp_before, grp_after, cmd_before, cmd_after, unresolved = _anchor_maps(
        tool, flow, slots, hooks or []
    )

    lines: list[str] = []
    title = f"{tool.display_name} — {flow.stage}"
    if design_name:
        title += f" — design: {design_name}"
    lines += [
        "# " + "=" * 72,
        f"# {title}",
        f"# Generated by SiliconForge{(' — run ' + run_id) if run_id else ''}"
        f"{(' — ' + created) if created else ''}",
        "# Source of truth is the flow/tool YAML — regenerate rather than hand-edit.",
        "# " + "=" * 72,
    ]
    if tool.script.prologue:
        lines.append("")
        lines += tool.script.prologue

    for group in flow.group_order:
        commands = mapping.groups.get(group, [])
        gb = grp_before.get(group, [])
        ga = grp_after.get(group, [])
        if not commands and not gb and not ga:
            continue
        doc = flow.group_docs.get(group, "")
        lines.append("")
        lines.append(f"# ---- {group}{(': ' + doc) if doc else ''} ----")
        rationale = flow.knowledge.rationale.get(group)
        if rationale:
            lines.append(f"# why: {rationale}")
        lines += gb
        where = f"stage '{flow.stage}' group '{group}'"
        for cspec in commands:
            if cspec.id and cspec.id in cmd_before:
                lines += cmd_before[cspec.id]
            lines.extend(_render_command(cspec, slots, list_style, where))
            if cspec.id and cspec.id in cmd_after:
                lines += cmd_after[cspec.id]
        lines += ga

    if unresolved:
        lines.append("")
        for a in unresolved:
            lines.append(
                f"# [siliconforge] hook anchor '{a}' matched no group or command id "
                f"in stage '{flow.stage}' — not injected"
            )

    if tool.script.epilogue:
        lines.append("")
        lines += tool.script.epilogue
    return "\n".join(lines).rstrip() + "\n"

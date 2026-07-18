"""Project loading: files are the source of truth.

A *project* is a directory containing ``design.yaml`` plus optional ``tools/``,
``flows/`` and ``recipes/`` directories. Anything not defined by the project
falls back to SiliconForge's packaged defaults (``siliconforge/data/``); a
project file with the same id shadows the packaged one. The GUI and CLI both
operate on these files — never on hidden state — so text-editor edits and GUI
edits are always equivalent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from .errors import LoadError
from .models import FlowDef, ProjectDef, RecipeDef, TechDef, ToolDef

PACKAGED_DATA = Path(__file__).resolve().parent.parent / "data"


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        with open(path) as fh:
            data = yaml.safe_load(fh)
    except FileNotFoundError:
        raise LoadError(str(path), "file not found")
    except yaml.YAMLError as e:
        raise LoadError(str(path), f"invalid YAML — {e}")
    if not isinstance(data, dict):
        raise LoadError(str(path), "expected a YAML mapping at the top level")
    return data


def _friendly_validation(path: Path, err: ValidationError) -> LoadError:
    """Turn pydantic's error list into short 'field: problem' lines."""
    lines = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(top level)"
        lines.append(f"{loc}: {e['msg']}")
    return LoadError(str(path), "; ".join(lines))


def _load_model(path: Path, model: type) -> Any:
    data = _read_yaml(path)
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise _friendly_validation(path, e)


@dataclass
class Issue:
    """A validation finding, phrased for humans."""

    level: str  # "error" | "warning"
    where: str  # file or logical location
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.where}: {self.message}"


class Project:
    """A loaded project: design + resolved flows/tools/recipes."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        design_path = self.root / "design.yaml"
        self.project: ProjectDef = _load_model(design_path, ProjectDef)
        self._tech: TechDef | None = self._load_tech()
        self._flows: dict[str, tuple[FlowDef, Path]] = {}
        self._tools: dict[str, tuple[ToolDef, Path]] = {}
        self._recipes: dict[tuple[str, str], tuple[RecipeDef, Path]] = {}
        self._discover()

    def _tech_path(self) -> Path | None:
        if not self.project.tech:
            return None
        p = Path(self.project.tech)
        return p if p.is_absolute() else (self.root / p)

    def _load_tech(self) -> TechDef | None:
        path = self._tech_path()
        if path is None:
            return None
        if not path.is_file():
            raise LoadError(
                str(path),
                f"tech file not found (design.yaml 'tech: {self.project.tech}')",
            )
        return _load_model(path, TechDef)

    # -- discovery (packaged defaults first, project shadows them) ---------- #
    def _discover(self) -> None:
        for base in (PACKAGED_DATA, self.root):
            flows_dir = base / "flows"
            if flows_dir.is_dir():
                for p in sorted(flows_dir.glob("*.yaml")):
                    flow: FlowDef = _load_model(p, FlowDef)
                    self._flows[flow.stage] = (flow, p)
            tools_dir = base / "tools"
            if tools_dir.is_dir():
                for p in sorted(tools_dir.glob("*.yaml")):
                    tool: ToolDef = _load_model(p, ToolDef)
                    if tool.extends is not None:
                        # Reserved field: fail loudly rather than silently no-op.
                        raise LoadError(str(p), "'extends:' is not supported yet — remove it")
                    self._tools[tool.tool] = (tool, p)
            recipes_dir = base / "recipes"
            if recipes_dir.is_dir():
                for p in sorted(recipes_dir.glob("**/*.yaml")):
                    recipe: RecipeDef = _load_model(p, RecipeDef)
                    self._recipes[(recipe.stage, recipe.recipe)] = (recipe, p)

    # -- accessors ----------------------------------------------------------#
    @property
    def design(self) -> ProjectDef:
        return self.project

    @property
    def tech_def(self) -> TechDef | None:
        """The loaded tech bundle (None when the project has no ``tech:``)."""
        return self._tech

    @property
    def resolved_design(self) -> ProjectDef:
        """The project with its ``tech:`` PDK merged in — used for binding.

        ``vars`` and ``libraries`` from the referenced tech file are the base; the
        project's own inline values override them — per-key for ``vars``, and
        NAME-KEYED for ``libraries`` (a project corner with the same name replaces
        the tech's; new names are appended after the tech catalog). So a project
        can add or tweak one corner without repeating the whole catalog. The raw
        project is left untouched, so ``save_design`` never inlines PDK paths
        back into ``design.yaml``.
        """
        if self._tech is None:
            return self.project
        by_name = {lib.name: lib for lib in self.project.libraries}
        libraries = [by_name.pop(lib.name, lib) for lib in self._tech.libraries]
        libraries += [lib for lib in self.project.libraries if lib.name in by_name]
        return self.project.model_copy(
            update={
                "vars": {**self._tech.vars, **self.project.vars},
                "libraries": libraries,
            }
        )

    def flows(self) -> list[FlowDef]:
        return [f for f, _ in self._flows.values()]

    def flow(self, stage: str) -> FlowDef:
        if stage not in self._flows:
            known = ", ".join(sorted(self._flows)) or "(none)"
            raise LoadError(str(self.root), f"no flow for stage '{stage}' (known stages: {known})")
        return self._flows[stage][0]

    def tools(self) -> list[ToolDef]:
        return [t for t, _ in self._tools.values()]

    def tool(self, tool_id: str) -> ToolDef:
        if tool_id not in self._tools:
            known = ", ".join(sorted(self._tools)) or "(none)"
            raise LoadError(str(self.root), f"unknown tool '{tool_id}' (known tools: {known})")
        return self._tools[tool_id][0]

    def tool_source(self, tool_id: str) -> Path:
        self.tool(tool_id)
        return self._tools[tool_id][1]

    def recipes(self, stage: str | None = None) -> list[RecipeDef]:
        return [r for (s, _), (r, _p) in self._recipes.items() if stage is None or s == stage]

    def recipe(self, stage: str, name: str) -> RecipeDef:
        key = (stage, name)
        if key not in self._recipes:
            known = ", ".join(sorted(n for s, n in self._recipes if s == stage)) or "(none)"
            raise LoadError(
                str(self.root),
                f"unknown recipe '{name}' for stage '{stage}' (known: {known})",
            )
        return self._recipes[key][0]

    @property
    def runs_root(self) -> Path:
        return self.root / self.project.runs_dir

    # -- write-back (GUI/API edits land in project files, never packaged) --- #
    def save_tool(self, tool: ToolDef) -> Path:
        path = self.root / "tools" / f"{tool.tool}.yaml"
        _dump_model(tool, path)
        self._tools[tool.tool] = (tool, path)
        return path

    def save_design(self, project: ProjectDef) -> Path:
        path = self.root / "design.yaml"
        _dump_model(project, path)
        self.project = project
        # The tech reference may have changed — reload so resolved_design never
        # serves a stale merge.
        self._tech = self._load_tech()
        return path

    def save_tech(self, tech: TechDef) -> Path:
        """Write the referenced tech.yaml back (GUI edit path).

        Requires the project to have a ``tech:`` reference — a tech bundle has no
        canonical location of its own inside the project.
        """
        path = self._tech_path()
        if path is None:
            raise LoadError(str(self.root), "project has no 'tech:' reference to save to")
        _dump_model(tech, path)
        self._tech = tech
        return path

    # -- cross-file validation (friendly by design) ------------------------- #
    def validate(self) -> list[Issue]:
        issues: list[Issue] = []
        slot_universes: dict[str, set[str]] = {}
        for flow in self.flows():
            universe = set(flow.inputs) | set(flow.params)
            universe |= {spec.slot for spec in flow.reports.values()}
            universe |= {spec.slot for spec in flow.outputs.values()}
            slot_universes[flow.stage] = universe

        # Tools reference known groups and resolvable slots.
        for tool in self.tools():
            for stage, mapping in tool.stages.items():
                if stage not in self._flows:
                    issues.append(
                        Issue("warning", f"tools/{tool.tool}.yaml",
                              f"maps stage '{stage}' which has no flow definition")
                    )
                    continue
                flow = self.flow(stage)
                universe = slot_universes[stage]
                for gname, commands in mapping.groups.items():
                    if gname not in flow.group_order:
                        issues.append(
                            Issue("error", f"tools/{tool.tool}.yaml",
                                  f"stage '{stage}' group '{gname}' is not in the flow's "
                                  f"group_order {flow.group_order}")
                        )
                    for cspec in commands:
                        cmd_universe = universe | ({"item"} if cspec.foreach else set())
                        if cspec.foreach and cspec.foreach not in universe:
                            issues.append(
                                Issue("error", f"tools/{tool.tool}.yaml",
                                      f"stage '{stage}' command '{cspec.cmd}' foreach "
                                      f"references unknown slot '{cspec.foreach}'")
                            )
                        for token in _slot_tokens(cspec.str_args + cspec.when_guards):
                            # {item.<key>} is a structured-foreach element field —
                            # only checkable at render time.
                            if cspec.foreach and token.startswith("item."):
                                continue
                            if token not in cmd_universe:
                                issues.append(
                                    Issue("error", f"tools/{tool.tool}.yaml",
                                          f"stage '{stage}' command '{cspec.cmd}' references "
                                          f"unknown slot '{{{token}}}'")
                                )
                for raw in mapping.raw:
                    _, group = raw.anchor
                    if group not in flow.group_order:
                        issues.append(
                            Issue("error", f"tools/{tool.tool}.yaml",
                                  f"raw block anchored to unknown group '{group}'")
                        )
                # Gates whose metric this tool cannot produce (methodology gap).
                for gate in flow.knowledge.gates:
                    if gate.metric not in tool.metrics:
                        issues.append(
                            Issue("warning", f"tools/{tool.tool}.yaml",
                                  f"flow '{stage}' gate '{gate.id}' needs metric "
                                  f"'{gate.metric}' but this tool defines no pattern for it")
                        )
                # Decisions have the same producibility requirement as gates.
                for decision in flow.knowledge.decisions:
                    if decision.metric not in tool.metrics:
                        issues.append(
                            Issue("warning", f"tools/{tool.tool}.yaml",
                                  f"flow '{stage}' decision '{decision.when}' needs metric "
                                  f"'{decision.metric}' but this tool defines no pattern for it "
                                  f"— it will never trigger")
                        )

        # Metric extraction sources must be report slots of some flow.
        report_slots = {s for u in slot_universes.values() for s in u if s.startswith("rpt.")}
        for tool in self.tools():
            for mname, spec in tool.metrics.items():
                if spec.from_ not in report_slots:
                    issues.append(
                        Issue("warning", f"tools/{tool.tool}.yaml",
                              f"metric '{mname}' reads '{spec.from_}' which is not a "
                              f"report slot of any flow")
                    )

        # Design choices: stages, tools, recipes, overrides.
        for stage, choice in self.project.flow.items():
            where = "design.yaml"
            if stage not in self._flows:
                issues.append(Issue("error", where, f"flow.{stage}: no flow definition for this stage"))
                continue
            flow = self.flow(stage)
            if choice.tool not in self._tools:
                known = ", ".join(sorted(self._tools))
                issues.append(Issue("error", where,
                                    f"flow.{stage}: unknown tool '{choice.tool}' (known: {known})"))
            elif stage not in self.tool(choice.tool).stages:
                issues.append(Issue("error", where,
                                    f"flow.{stage}: tool '{choice.tool}' has no mapping for this stage"))
            if choice.recipe is not None:
                try:
                    recipe = self.recipe(stage, choice.recipe)
                except LoadError as e:
                    issues.append(Issue("error", where, f"flow.{stage}: {e.detail}"))
                else:
                    for pname in recipe.params:
                        if pname not in flow.params:
                            issues.append(Issue("error", where,
                                                f"recipe '{recipe.recipe}' sets unknown param '{pname}'"))
            for pname in choice.overrides:
                if pname not in flow.params:
                    issues.append(Issue("error", where,
                                        f"flow.{stage}: override for unknown param '{pname}' "
                                        f"(params: {', '.join(flow.params) or '(none)'})"))

        # Project Tcl hooks: anchor must name a real group or command id.
        for i, hook in enumerate(self.project.hooks):
            where = f"design.yaml hooks[{i}]"
            if hook.stage not in self._flows:
                issues.append(Issue("warning", where,
                                    f"hook targets stage '{hook.stage}' which has no flow"))
                continue
            _, point = hook.anchor
            flow = self.flow(hook.stage)
            tool_ids = (
                [hook.tool] if hook.tool
                else [c.tool for s, c in self.project.flow.items() if s == hook.stage]
            )
            cmd_ids: set[str] = set()
            for tid in tool_ids:
                if tid in self._tools and hook.stage in self.tool(tid).stages:
                    for cmds in self.tool(tid).stages[hook.stage].groups.values():
                        cmd_ids |= {c.id for c in cmds if c.id}
            if point not in flow.group_order and point not in cmd_ids:
                issues.append(Issue("warning", where,
                                    f"hook anchor '{point}' matches no group or command id "
                                    f"in stage '{hook.stage}' — it will not be injected"))

        # MMMC corner activation + UPF voltage cross-checks.
        resolved = self.resolved_design
        catalog = {lib.name: lib for lib in resolved.libraries}
        active_names: list[str] = []
        for check, names in (resolved.corners or {}).items():
            for n in names:
                if n not in catalog:
                    issues.append(Issue(
                        "error", "design.yaml",
                        f"corners.{check}: unknown corner '{n}' "
                        f"(library catalog has: {', '.join(catalog) or '(none)'})"))
                elif n not in active_names:
                    active_names.append(n)
        if resolved.corners and not self.project.design.sdc_files:
            issues.append(Issue(
                "error", "design.yaml",
                "corners: MMMC analysis views need timing intent — add sdc_files"))
        domain_voltages = set(resolved.upf.domains.values())
        for n in active_names:
            pvt = catalog[n].pvt
            if pvt is None or pvt.voltage is None:
                issues.append(Issue(
                    "warning", "design.yaml",
                    f"corner '{n}' is active but its library entry declares no "
                    f"pvt.voltage — UPF voltage cross-check skipped for it"))
            elif domain_voltages and not any(
                abs(pvt.voltage - v) < 1e-3 for v in domain_voltages
            ):
                issues.append(Issue(
                    "warning", "design.yaml",
                    f"corner '{n}' is {pvt.voltage} V but no UPF domain supply matches "
                    f"(domains: {resolved.upf.domains}) — check the corner/voltage pairing"))
        return issues


def _slot_tokens(strings: list[str]) -> set[str]:
    from .util import SLOT_RE

    tokens: set[str] = set()
    for s in strings:
        # '{{...}}' is an escaped literal brace, not a slot reference.
        stripped = s.replace("{{", "").replace("}}", "")
        tokens |= set(SLOT_RE.findall(stripped))
    return tokens


def _dump_model(model: BaseModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = model.model_dump(by_alias=True, exclude_none=True)
    with open(path, "w") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)

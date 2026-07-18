"""Pydantic models for every source-of-truth file.

These mirror the v1 schemas agreed in planning:

- ``tools/<tool>.yaml``   -> :class:`ToolDef`      (commands in, metrics out)
- ``flows/<stage>.yaml``  -> :class:`FlowDef`      (groups, slots, knowledge)
- ``recipes/...yaml``     -> :class:`RecipeDef`    (named parameter bundles)
- ``design.yaml``         -> :class:`ProjectDef`   (design + per-stage choices)
- ``runs/.../manifest.yaml`` -> :class:`RunManifest`

Principles encoded here:
- Intents are coarse GROUPS (all reads one group, all writes one group).
- Tools are pure data + a raw escape hatch; no per-tool code.
- Gates/decisions use a deliberately tiny comparator grammar (no eval).
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Slot values that can be bound into commands. list[dict] carries structured
# foreach elements (e.g. MMMC corners) — rendered via {item.<key>} references.
SlotValue = str | int | float | bool | list[str] | list[dict[str, Any]] | None

# Number: plain decimal or scientific notation (timing/leakage thresholds like 1e-9).
_NUM = r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
_CHECK_RE = re.compile(rf"^\s*(>=|<=|==|!=|>|<)\s*({_NUM})\s*$")
_WHEN_RE = re.compile(rf"^\s*([A-Za-z_][\w.]*)\s*(>=|<=|==|!=|>|<)\s*({_NUM})\s*$")


def _compare(value: float, op: str, num: float) -> bool:
    """Comparator for gates/decisions. ==/!= use a tolerance — report values are
    parsed floats, and exact float equality is fragile against rounding."""
    if op == "==":
        return math.isclose(value, num, rel_tol=1e-9, abs_tol=1e-12)
    if op == "!=":
        return not math.isclose(value, num, rel_tol=1e-9, abs_tol=1e-12)
    return {
        ">=": value >= num,
        "<=": value <= num,
        ">": value > num,
        "<": value < num,
    }[op]


class SFModel(BaseModel):
    """Base: forbid unknown keys so typos in YAML fail loudly and early."""

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- #
# Tool definition (tools/<tool>.yaml)
# --------------------------------------------------------------------------- #
class Formatting(SFModel):
    list_style: Literal["tcl_braces", "space"] = "tcl_braces"
    path_style: Literal["as_is"] = "as_is"


class ScriptFraming(SFModel):
    prologue: list[str] = Field(default_factory=list)
    epilogue: list[str] = Field(default_factory=list)


class LaunchSpec(SFModel):
    """How to invoke a tool on a generated script (launch-as-data).

    The runner substitutes ``{script}`` with the run script's filename and runs
    ``executable`` in the run directory. Success is exit-code based, with an
    optional list of error regexes that mark failure even on a zero exit.
    """

    executable: str  # fc_shell | genus | innovus | dc_shell | ...
    args: list[str] = Field(default_factory=lambda: ["-f", "{script}"])
    batch: bool = True
    success_exit_codes: list[int] = Field(default_factory=lambda: [0])
    error_patterns: list[str] = Field(default_factory=list)

    @field_validator("error_patterns")
    @classmethod
    def _valid_regex(cls, v: list[str]) -> list[str]:
        for p in v:
            try:
                re.compile(p)
            except re.error as e:
                raise ValueError(f"invalid error_pattern regex {p!r}: {e}")
        return v


class CommandSpec(SFModel):
    """One command: keyword + ordered args. Fully user-editable/extensible."""

    id: str | None = None  # stable anchor for GUI toggles/diffs
    cmd: str
    args: list[str | int | float] = Field(default_factory=list)
    enabled: bool = True
    # "{slot}": skip if slot empty/unset; "!{slot}": inverse. A LIST of guards
    # is AND semantics — every guard must pass (e.g. ["!{corners}", "{qrc_tech}"]).
    when: str | list[str] | None = None

    @field_validator("when")
    @classmethod
    def _when_is_slot_ref(cls, v: str | list[str] | None) -> str | list[str] | None:
        # A bare literal (e.g. 'when: enabled') is always truthy and the guard
        # silently never skips — reject the typo at load time.
        guards = [v] if isinstance(v, str) else (v or [])
        for g in guards:
            if not re.fullmatch(r"!?\{[A-Za-z_][\w.]*\}", g.strip()):
                raise ValueError(
                    f"when must be a slot guard like '{{slot}}' or '!{{slot}}' (got {g!r})"
                )
        return v

    @property
    def when_guards(self) -> list[str]:
        if self.when is None:
            return []
        return [self.when] if isinstance(self.when, str) else list(self.when)
    foreach: str | None = None  # list slot: emit once per element, element = {item}
    note: str | None = None  # per-command rationale, shown in the GUI

    @property
    def str_args(self) -> list[str]:
        return [str(a) for a in self.args]


class RawBlock(SFModel):
    """Escape hatch: verbatim lines anchored before/after a group."""

    before: str | None = None
    after: str | None = None
    lines: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_anchor(self) -> "RawBlock":
        if bool(self.before) == bool(self.after):
            raise ValueError("raw block needs exactly one of 'before:' or 'after:' (a group name)")
        return self

    @property
    def anchor(self) -> tuple[str, str]:
        return ("before", self.before) if self.before else ("after", self.after)  # type: ignore[return-value]


class StageMapping(SFModel):
    """A tool's command mapping for one stage: group name -> commands."""

    groups: dict[str, list[CommandSpec]] = Field(default_factory=dict)
    raw: list[RawBlock] = Field(default_factory=list)


class MetricSpec(SFModel):
    """How THIS tool's report text yields one canonical metric."""

    from_: str = Field(alias="from")  # report slot, e.g. "rpt.timing"
    pattern: str  # regex; first capture group is the value
    unit: str | None = None
    scale: float = 1.0
    # Some EDA reports phrase the clean case in WORDS with no number to capture
    # (e.g. verifyPowerVia: "Found no problems or warnings."). When this regex
    # matches, the metric is 0 and `pattern` is not consulted.
    clean_pattern: str | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @field_validator("pattern")
    @classmethod
    def _compilable_with_group(cls, v: str) -> str:
        try:
            rx = re.compile(v)
        except re.error as e:
            raise ValueError(f"invalid regex: {e}")
        if rx.groups < 1:
            raise ValueError("pattern needs one capture group ( ) around the value")
        return v

    @field_validator("clean_pattern")
    @classmethod
    def _clean_compilable(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                re.compile(v)
            except re.error as e:
                raise ValueError(f"invalid clean_pattern regex: {e}")
        return v


class ToolDef(SFModel):
    """A tool is one editable file: commands in, metrics out. No code."""

    tool: str
    display_name: str
    vendor: str | None = None
    language: Literal["tcl"] = "tcl"
    version_note: str | None = None
    extends: str | None = None  # reserved for later increments
    formatting: Formatting = Field(default_factory=Formatting)
    script: ScriptFraming = Field(default_factory=ScriptFraming)
    launch: LaunchSpec | None = None  # how to invoke the tool (execution layer)
    stages: dict[str, StageMapping] = Field(default_factory=dict)
    metrics: dict[str, MetricSpec] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Flow definition (flows/<stage>.yaml)
# --------------------------------------------------------------------------- #
class InputSpec(SFModel):
    """A slot fed from the design (stage handoff contract)."""

    from_: str = Field(alias="from")  # dotted path into the project, e.g. design.top
    required: bool = False

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ParamSpec(SFModel):
    """A user-tunable slot. ``level`` drives expertise-adaptive visibility."""

    type: Literal["string", "int", "float", "bool", "enum", "list"] = "string"
    values: list[str] | None = None  # for enum
    default: SlotValue = None
    required: bool = False
    level: Literal["guided", "standard", "expert"] = "standard"
    doc: str | None = None

    @model_validator(mode="after")
    def _enum_has_values(self) -> "ParamSpec":
        if self.type == "enum" and not self.values:
            raise ValueError("enum param needs 'values: [...]'")
        return self


class PathSpec(SFModel):
    """A report or output product: canonical slot + default path."""

    slot: str  # e.g. "rpt.timing" / "out.netlist"
    default: str  # may reference {top} etc.


class GateSpec(SFModel):
    """Metric-gated closure: check a parsed number, warn or stop."""

    id: str
    metric: str
    check: str  # "<op> <number>", e.g. ">= 0"
    on_fail: Literal["warn", "stop"] = "warn"
    message: str | None = None
    # Applicability: name of an INPUT slot; when that slot was empty at generate
    # time the gate is skipped entirely (not "no data"). E.g. the multivoltage
    # gate applies only when the design has UPF: `applies: upf_files`.
    applies: str | None = None

    @field_validator("check")
    @classmethod
    def _check_grammar(cls, v: str) -> str:
        if not _CHECK_RE.match(v):
            raise ValueError(f"check must look like '>= 0' or '< 1.5' (got {v!r})")
        return v

    def evaluate(self, value: float) -> bool:
        m = _CHECK_RE.match(self.check)
        assert m  # validated at load
        op, num = m.group(1), float(m.group(2))
        return _compare(value, op, num)


class DecisionSpec(SFModel):
    """Captured expert reaction: when a condition holds, surface a suggestion."""

    when: str  # "<metric> <op> <number>"
    suggest: str
    tags: list[str] = Field(default_factory=list)

    @field_validator("when")
    @classmethod
    def _when_grammar(cls, v: str) -> str:
        if not _WHEN_RE.match(v):
            raise ValueError(f"when must look like 'worst_slack_ns < 0' (got {v!r})")
        return v

    @property
    def metric(self) -> str:
        m = _WHEN_RE.match(self.when)
        assert m
        return m.group(1)

    def triggered(self, value: float) -> bool:
        m = _WHEN_RE.match(self.when)
        assert m
        op, num = m.group(2), float(m.group(3))
        return _compare(value, op, num)


class Knowledge(SFModel):
    """The methodology layer: why, guardrails, and expert reactions."""

    rationale: dict[str, str] = Field(default_factory=dict)  # group/param -> why
    gates: list[GateSpec] = Field(default_factory=list)
    decisions: list[DecisionSpec] = Field(default_factory=list)


class FlowDef(SFModel):
    """Tool-agnostic stage contract + methodology."""

    stage: str
    title: str | None = None
    order: int = 100  # pipeline position for dashboard/summary sorting
    group_order: list[str]
    group_docs: dict[str, str] = Field(default_factory=dict)
    inputs: dict[str, InputSpec] = Field(default_factory=dict)
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    reports: dict[str, PathSpec] = Field(default_factory=dict)
    outputs: dict[str, PathSpec] = Field(default_factory=dict)
    knowledge: Knowledge = Field(default_factory=Knowledge)

    @model_validator(mode="after")
    def _no_slot_collisions(self) -> "FlowDef":
        seen: dict[str, str] = {}
        for kind, names in (
            ("inputs", self.inputs),
            ("params", self.params),
            # Report/output slots share the same namespace at bind time — a
            # collision would silently overwrite a bound input/param.
            ("reports", [s.slot for s in self.reports.values()]),
            ("outputs", [s.slot for s in self.outputs.values()]),
        ):
            for name in names:
                if name in seen:
                    raise ValueError(f"slot '{name}' defined in both {seen[name]} and {kind}")
                seen[name] = kind
        return self


# --------------------------------------------------------------------------- #
# Recipe (recipes/<stage>/<name>.yaml)
# --------------------------------------------------------------------------- #
class RecipeDef(SFModel):
    recipe: str
    stage: str
    note: str | None = None
    params: dict[str, SlotValue] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Project / design (design.yaml)
# --------------------------------------------------------------------------- #
class PVT(SFModel):
    """One process/voltage/temperature point (drives UPF-voltage validation)."""

    process: str | None = None  # ss / tt / ff / ssg / ffg ...
    voltage: float | None = None  # volts
    temp: float | None = None  # celsius


class LibraryCorner(SFModel):
    name: str = "typical"
    # PVT identity of this corner + optional Vt flavor (svt/lvt/hvt). A corner
    # may carry MULTIPLE timing libs (multi-Vt lib group for one PVT point).
    pvt: PVT | None = None
    vt_class: str | None = None
    search_paths: list[str] = Field(default_factory=list)
    timing_libs: list[str] = Field(default_factory=list)
    # Cadence / LEF-based physical views
    lef_files: list[str] = Field(default_factory=list)
    tech_lef: str | None = None
    qrc_tech: str | None = None
    # Synopsys NDM / Fusion Compiler physical views
    ndm_ref_libs: list[str] = Field(default_factory=list)
    tech_file: str | None = None  # create_lib -technology <tf>
    tluplus_max: str | None = None  # read_parasitic_tech -tlup ... (worst RC / -late_spec)
    tluplus_min: str | None = None  # read_parasitic_tech -tlup ... (best RC / -early_spec)
    tluplus_map: str | None = None  # shared -layermap


class TechInfo(SFModel):
    """Human-facing identity of a PDK (metadata only; no paths)."""

    name: str
    node: str | None = None  # e.g. "22nm"
    process: str | None = None  # e.g. "TSMC 22nm ULL (tcbn22ullbwp30p140, 9-track)"
    description: str | None = None


class TechDef(SFModel):
    """A reusable per-PDK bundle: ``tech/<pdk>/tech.yaml``.

    Carries all the site-specific PDK paths + tech settings that used to be
    inlined into every ``design.yaml``. A project references one via ``tech:``;
    the loader merges its ``vars`` and ``libraries`` under the project's own (see
    :meth:`Project.resolved_design`), so flow inputs like ``libraries[0].timing_libs``
    resolve unchanged.
    """

    tech: TechInfo
    vars: dict[str, str] = Field(default_factory=dict)
    libraries: list["LibraryCorner"] = Field(default_factory=list)


class DesignCore(SFModel):
    name: str
    top: str
    rtl_language: Literal["verilog", "systemverilog", "vhdl"] = "systemverilog"
    rtl_files: list[str] = Field(default_factory=list)
    include_dirs: list[str] = Field(default_factory=list)
    defines: dict[str, str] = Field(default_factory=dict)
    sdc_files: list[str] = Field(default_factory=list)
    upf_files: list[str] = Field(default_factory=list)  # UPF power intent (load_upf)


class DockerConfig(SFModel):
    """Run tools inside a container (``--backend docker``).

    The tool env often lives in a login shell the container sets up (e.g. Cadence
    on this site is configured in csh via ``source /root/.cshrc``), so ``shell``
    defaults to that and :class:`EnvConfig.setup` supplies the source line. The
    runner wraps the command as
    ``docker exec -w <run_dir> <container> <shell> -c '<setup>; <cmd>'``. Because
    the project tree is bind-mounted 1:1 into the container, the host run-dir path
    is valid inside it with no translation.
    """

    container: str
    shell: str = "bash"
    exec_flags: list[str] = Field(default_factory=list)  # extra `docker exec` flags


class EnvConfig(SFModel):
    """Site environment prepended to executed commands.

    Lines are run in a shell before the tool (e.g. ``source /root/.cshrc``,
    ``module load innovus``, ``export LM_LICENSE_FILE=...``). Empty by default so
    non-Linux/local runs invoke the executable directly. When ``docker`` is set the
    run executes inside that container (see :class:`DockerConfig`).
    """

    setup: list[str] = Field(default_factory=list)
    docker: DockerConfig | None = None
    # Prepended to every tool command (before the executable). Site/licensing
    # workarounds live here, e.g. ["faketime", "2022-09-01"] when a license
    # server is date-broken. Removable without touching any tool definition.
    command_prefix: list[str] = Field(default_factory=list)


class LSFConfig(SFModel):
    """LSF submission parameters for ``bsub`` (site-specific)."""

    queue: str | None = None
    cores: int = 1
    resource: str | None = None  # -R "..."
    project: str | None = None  # -P
    extra: list[str] = Field(default_factory=list)  # extra bsub args


class DFTConfig(SFModel):
    """Design-wide DFT / scan configuration.

    ``enable`` turns scan insertion on for the whole design: synthesis stitches
    scan chains and writes a scandef; P&R reads it for scan-aware placement +
    reorder. Off -> synthesis maps to plain (non-scan) flops. Exposed to tool
    mappings as flow inputs via ``from: dft.*``.
    """

    enable: bool = False
    scan_style: str = "muxed_scan"
    scan_enable_port: str = "scan_en"
    reorder: bool = True


class HookSpec(SFModel):
    """User Tcl injected into a generated script (the project-level escape hatch).

    Anchored ``before`` or ``after`` (exactly one) a **group name or a command
    ``id``** in that stage — so hooks can land between any two commands. ``tool``
    limits the hook to one tool (default: any tool that runs the stage). ``lines``
    are Tcl; ``{slot}`` references are substituted (``{{}}`` escapes literal braces).
    """

    stage: str
    tool: str | None = None
    before: str | None = None
    after: str | None = None
    lines: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_anchor(self) -> "HookSpec":
        if bool(self.before) == bool(self.after):
            raise ValueError("hook needs exactly one of 'before:' or 'after:' (a group or command id)")
        return self

    @property
    def anchor(self) -> tuple[str, str]:
        return ("before", self.before) if self.before else ("after", self.after)  # type: ignore[return-value]


class StageChoice(SFModel):
    """Which tool + recipe a stage uses for this design, plus overrides."""

    tool: str
    recipe: str | None = None
    overrides: dict[str, SlotValue] = Field(default_factory=dict)
    lsf: LSFConfig | None = None  # per-stage LSF override


class UPFConfig(SFModel):
    """Power-intent voltage assignment: domain name -> supply voltage (V).

    Cross-checked against active corners' ``pvt.voltage`` at validation.
    """

    domains: dict[str, float] = Field(default_factory=dict)


class ProjectDef(SFModel):
    design: DesignCore
    tech: str | None = None  # path to a tech/<pdk>/tech.yaml, relative to project root
    vars: dict[str, str] = Field(default_factory=dict)
    libraries: list[LibraryCorner] = Field(default_factory=list)
    # MMMC activation: check type -> active corner names from the library
    # catalog, e.g. {setup: [ss_0p72v_125c], hold: [ff_0p88v_m40c]}.
    # Absent/empty -> single-corner behavior (libraries[0]), no migration needed.
    corners: dict[str, list[str]] = Field(default_factory=dict)
    upf: UPFConfig = Field(default_factory=UPFConfig)
    flow: dict[str, StageChoice] = Field(default_factory=dict)
    environment: EnvConfig = Field(default_factory=EnvConfig)
    lsf: LSFConfig = Field(default_factory=LSFConfig)
    dft: DFTConfig = Field(default_factory=DFTConfig)
    hooks: list[HookSpec] = Field(default_factory=list)
    runs_dir: str = "runs"


# --------------------------------------------------------------------------- #
# Run manifest (runs/<stage>/<run-id>/manifest.yaml)
# --------------------------------------------------------------------------- #
class RunManifest(SFModel):
    run_id: str
    stage: str
    tool: str
    created: str  # ISO timestamp
    design: str
    params: dict[str, SlotValue] = Field(default_factory=dict)
    # Bound input slots at generate time (audit + gate `applies:` evaluation).
    # Empty on manifests from before this field existed.
    inputs: dict[str, SlotValue] = Field(default_factory=dict)
    reports: dict[str, str] = Field(default_factory=dict)  # slot -> relative path
    outputs: dict[str, str] = Field(default_factory=dict)
    script: str = "run.tcl"
    mapping_snapshot: str = "mapping.yaml"


class ExecState(SFModel):
    """Execution state of a run (persisted as exec.yaml alongside the manifest)."""

    backend: Literal["local", "lsf", "docker"] = "local"
    status: Literal["generated", "submitted", "running", "succeeded", "failed"] = "generated"
    command: str = ""
    job_id: str | None = None
    pid: int | None = None  # local/docker child pid — lets a NEW process reap orphans
    host: str | None = None
    submitted_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    log: str = "log.txt"


class GateResult(SFModel):
    id: str
    metric: str
    check: str
    value: float | None = None
    passed: bool | None = None  # None => metric unavailable
    on_fail: str = "warn"
    message: str | None = None


class IngestResult(SFModel):
    """Written to the run dir at ingest; consumed by dashboard/results views."""

    metrics: dict[str, float | None] = Field(default_factory=dict)
    missing_reports: list[str] = Field(default_factory=list)
    gates: list[GateResult] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    status: Literal["pass", "warn", "stop", "incomplete"] = "pass"

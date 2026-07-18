"""Gate evaluation and decision surfacing: the metric-gated closure loop.

Gates are guardrails ("don't proceed unless WNS >= 0"); decisions are the
captured expert reactions ("if WNS < 0, raise effort / audit exceptions").
Both consume canonical metrics only — never raw report text.
"""

from __future__ import annotations

from typing import Any

from .models import GateResult, IngestResult, Knowledge


def evaluate_knowledge(
    knowledge: Knowledge,
    metrics: dict[str, float | None],
    missing_reports: list[str] | None = None,
    inputs: dict[str, Any] | None = None,
) -> IngestResult:
    """``inputs`` is the run's bound-input snapshot (manifest.inputs) — used for
    gate ``applies:`` guards. A gate whose applies-slot was empty at generate
    time is skipped entirely (absent from results), not reported as no-data.
    Manifests from before the snapshot existed lack the key -> gate evaluates
    as before (never silently skip a gate on old data)."""
    inputs = inputs or {}
    gate_results: list[GateResult] = []
    any_stop = any_warn = any_nodata = False

    for gate in knowledge.gates:
        if gate.applies is not None and gate.applies in inputs and not inputs[gate.applies]:
            continue  # not applicable to this design (e.g. mv gate, no UPF)
        value = metrics.get(gate.metric)
        if value is None:
            gate_results.append(
                GateResult(
                    id=gate.id, metric=gate.metric, check=gate.check,
                    value=None, passed=None, on_fail=gate.on_fail,
                    message=f"metric '{gate.metric}' unavailable — report missing or pattern unmatched",
                )
            )
            any_nodata = True
            continue
        passed = gate.evaluate(value)
        gate_results.append(
            GateResult(
                id=gate.id, metric=gate.metric, check=gate.check,
                value=value, passed=passed, on_fail=gate.on_fail,
                message=gate.message if not passed else None,
            )
        )
        if not passed:
            if gate.on_fail == "stop":
                any_stop = True
            else:
                any_warn = True

    suggestions = [
        d.suggest
        for d in knowledge.decisions
        if metrics.get(d.metric) is not None and d.triggered(metrics[d.metric])  # type: ignore[arg-type]
    ]

    if any_stop:
        status = "stop"
    elif any_warn:
        status = "warn"
    elif any_nodata:
        status = "incomplete"
    else:
        status = "pass"

    return IngestResult(
        metrics=metrics,
        missing_reports=missing_reports or [],
        gates=gate_results,
        suggestions=suggestions,
        status=status,  # type: ignore[arg-type]
    )

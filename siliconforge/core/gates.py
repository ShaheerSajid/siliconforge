"""Gate evaluation and decision surfacing: the metric-gated closure loop.

Gates are guardrails ("don't proceed unless WNS >= 0"); decisions are the
captured expert reactions ("if WNS < 0, raise effort / audit exceptions").
Both consume canonical metrics only — never raw report text.
"""

from __future__ import annotations

from .models import GateResult, IngestResult, Knowledge


def evaluate_knowledge(
    knowledge: Knowledge,
    metrics: dict[str, float | None],
    missing_reports: list[str] | None = None,
) -> IngestResult:
    gate_results: list[GateResult] = []
    any_stop = any_warn = any_nodata = False

    for gate in knowledge.gates:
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

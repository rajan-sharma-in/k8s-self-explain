from __future__ import annotations

import uuid
from typing import List

from pydantic import BaseModel, ConfigDict, Field

from .diagnose_playbooks import DiagnosisMatch, classify_diagnosis
from .objective import Objective, ObjectiveOperation
from .planner import Plan, PlanStep, StepType


class ReflectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective_satisfied: bool
    reason: str
    proposed_next_steps: List[PlanStep] = Field(default_factory=list)
    diagnosis: DiagnosisMatch = Field(default_factory=DiagnosisMatch)


def _ev_types(bundle) -> set[str]:
    return {str(ev.get("type", "")) for ev in bundle.evidence_items}


def _make_step(step_type: StepType, inputs: dict, expected_outputs: list[str]) -> PlanStep:
    return PlanStep(
        step_id=str(uuid.uuid4()),
        step_type=step_type,
        inputs=inputs,
        expected_outputs=expected_outputs,
        stop_conditions=[],
    )


def reflect_round(
    objective: Objective,
    plan: Plan,
    bundle,
    round_index: int,
    max_rounds: int,
) -> ReflectionResult:
    diagnosis = classify_diagnosis(bundle.evidence_items, bundle.gaps)

    if bundle.blocked:
        return ReflectionResult(
            objective_satisfied=False,
            reason="execution blocked by RBAC or missing logs access",
            proposed_next_steps=[],
            diagnosis=diagnosis,
        )

    ev_types = _ev_types(bundle)
    nonexistence = [ev for ev in bundle.evidence_items if ev.get("type") == "non_existence"]
    has_list = any(t.endswith("_list") or t == "list_summary" for t in ev_types)
    has_get = any(t.endswith("_status") or t == "resource_get" for t in ev_types)
    has_diff = "diff_result" in ev_types
    has_events = "event" in ev_types
    has_logs = "pod_logs" in ev_types
    has_log_diag = "log_diagnosis" in ev_types
    has_capabilities = "coverage_report" in ev_types or "prerequisites_report" in ev_types
    has_memory = "memory_hit" in ev_types or "memory_timeline" in ev_types or "memory_status" in ev_types

    satisfied = False
    reason = "insufficient evidence"

    if nonexistence:
        satisfied = True
        reason = "non-existence established"
    elif objective.operation == ObjectiveOperation.EXISTS:
        satisfied = has_get or has_list
        reason = "exists/absence evidence collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.COUNT:
        satisfied = "list_summary" in ev_types
        reason = "count summary collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.LIST:
        satisfied = has_list
        reason = "list evidence collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.DESCRIBE:
        satisfied = has_get or has_list
        reason = "describe evidence collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.DIFF:
        satisfied = has_diff
        reason = "diff evidence collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.HOWTO:
        satisfied = True
        reason = "how-to guidance does not require deep execution"
    elif objective.operation == ObjectiveOperation.CAPABILITIES:
        satisfied = has_capabilities
        reason = "capabilities report collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.SEMANTIC_SEARCH:
        satisfied = has_memory
        reason = "semantic memory evidence collected" if satisfied else reason
    elif objective.operation == ObjectiveOperation.DIAGNOSE:
        satisfied = bool(diagnosis.diagnosis_class) or has_log_diag or (has_get and has_events)
        reason = (
            f"diagnosis classified as {diagnosis.diagnosis_class}"
            if diagnosis.diagnosis_class
            else ("diagnostic evidence collected" if satisfied else reason)
        )

    if satisfied or round_index >= max_rounds:
        return ReflectionResult(
            objective_satisfied=satisfied,
            reason=reason if satisfied else f"{reason}; max rounds reached",
            proposed_next_steps=[],
            diagnosis=diagnosis,
        )

    # Iterative proposal for next steps.
    proposed: List[PlanStep] = []
    kind = (objective.target_kinds[0] if objective.target_kinds else "Pod")
    ns = objective.scope.namespace or "*"
    name = objective.scope.name

    if objective.operation == ObjectiveOperation.DIAGNOSE:
        if not has_events:
            proposed.append(
                _make_step(
                    StepType.EVENTS,
                    inputs={"kind": kind, "namespace": ns, "name": name, "limit": 30},
                    expected_outputs=["events.recent"],
                )
            )
        if name and not has_logs:
            proposed.append(
                _make_step(
                    StepType.LOGS,
                    inputs={"kind": kind, "namespace": ns, "name": name, "lines": 120},
                    expected_outputs=["logs.tail"],
                )
            )
    elif not has_list and not has_get:
        proposed.append(
            _make_step(
                StepType.LIST,
                inputs={"kind": kind, "namespace": ns, "limit": 100},
                expected_outputs=["resource.list", "list_summary"],
            )
        )

    return ReflectionResult(
        objective_satisfied=False,
        reason=reason,
        proposed_next_steps=proposed,
        diagnosis=diagnosis,
    )

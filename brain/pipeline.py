from __future__ import annotations

import time
from typing import Any, Dict, Optional

from .capability_model import ClusterCapabilityModel
from .catalog import ClusterCatalog, CatalogSnapshot
from .composer import FinalAnswer, compose_answer
from .executor import ObjectiveExecutionResult, execute_from_plan
from .input_classifier import classify_input
from .k8s_client import K8sClient
from .llm_selector import SelectionTrace, maybe_rewrite_answer, select_template
from .memory.ingest import persist_execution_evidence
from .normalizer import normalize_query
from .objective import Objective, ObjectiveOperation
from .planner import Plan, compile_template, objective_from_template
from .templates import get_template, validate_template_params
from .trace import TraceRecorder
from .config import settings


def operation_to_legacy_intent(operation: ObjectiveOperation) -> str:
    mapping = {
        ObjectiveOperation.EXISTS: "describe",
        ObjectiveOperation.COUNT: "inventory",
        ObjectiveOperation.LIST: "inventory",
        ObjectiveOperation.DESCRIBE: "describe",
        ObjectiveOperation.DIAGNOSE: "explain",
        ObjectiveOperation.DIFF: "change",
        ObjectiveOperation.HOWTO: "howto",
        ObjectiveOperation.CAPABILITIES: "describe",
        ObjectiveOperation.SEMANTIC_SEARCH: "describe",
    }
    return mapping.get(operation, "unknown")


def run(
    question: str,
    *,
    k8s: Optional[K8sClient] = None,
    catalog: Optional[ClusterCatalog] = None,
    catalog_snapshot: Optional[CatalogSnapshot] = None,
    capability_model: Optional[ClusterCapabilityModel] = None,
    max_rounds: int = 3,
    trace: Optional[TraceRecorder] = None,
) -> Dict[str, Any]:
    request_trace = trace or TraceRecorder()
    request_trace.annotate("question_length", len(question or ""))
    llm_budget_ms = max(int(settings.llm_budget_ms), 1)
    started = time.perf_counter()
    budget_deadline = started + (llm_budget_ms / 1000.0)

    def _remaining_budget_ms() -> int:
        return max(0, int((budget_deadline - time.perf_counter()) * 1000))

    with request_trace.span("input_classify"):
        input_cls = classify_input(question)
    request_trace.annotate("input_type", input_cls.input_type.value)
    with request_trace.span("normalize_query"):
        normalized_query = normalize_query(question, input_cls)
    request_trace.annotate("normalizer.intent", normalized_query.intent)
    request_trace.annotate("normalizer.confidence", normalized_query.confidence)

    local_k8s = k8s or K8sClient()
    local_catalog = catalog or ClusterCatalog()
    if catalog_snapshot is None:
        with request_trace.span("catalog_refresh"):
            local_catalog.refresh(local_k8s, scope="*")
            local_snapshot = local_catalog.snapshot_summary()
    else:
        local_snapshot = catalog_snapshot

    if capability_model is None:
        with request_trace.span("k8s_discovery"):
            local_capabilities = ClusterCapabilityModel.from_k8s(local_k8s)
    else:
        local_capabilities = capability_model

    # Deterministic high-confidence routing from normalized candidate routes.
    top_route = normalized_query.candidate_routes[0] if normalized_query.candidate_routes else None
    normalized_bypass = bool(normalized_query.deterministic_high_confidence and top_route is not None)
    if normalized_bypass:
        with request_trace.span("normalized_route"):
            template_id = str(top_route.template_id)
            params: Dict[str, Any] = dict(top_route.params or {})
            extras = params.get("extras")
            if not isinstance(extras, dict):
                extras = {}
                params["extras"] = extras
            extras["normalizer_confidence"] = normalized_query.confidence
            extras["normalized_intent"] = normalized_query.intent
            if normalized_query.primary_kind and "primary_kind" not in extras:
                extras["primary_kind"] = normalized_query.primary_kind
            spec = get_template(template_id)
            if spec:
                allowed = set(((spec.param_schema or {}).get("properties") or {}).keys())
                params = {k: v for k, v in params.items() if k in allowed}
            params, errors = validate_template_params(template_id, params)
            if errors:
                raise ValueError(f"normalized route invalid params for {template_id}: {'; '.join(errors)}")
            selection = SelectionTrace(
                mode="fallback",
                template_id=template_id,
                confidence=float(normalized_query.confidence),
                params=params,
                assumptions=["deterministic normalizer route"],
                missing_inputs=[],
                input_type=input_cls.input_type.value,
                derived_intent=normalized_query.derived_template_id,
                llm_error=None,
                latency_ms=0,
                reason="high-confidence deterministic normalization",
            )
    else:
        # LLM-first selection: template + params. Deterministic fallback happens inside selector.
        selection = select_template(
            question,
            local_capabilities,
            local_snapshot,
            trace=request_trace,
            input_classification=input_cls,
            normalized_query=normalized_query,
            budget_ms=_remaining_budget_ms(),
        )
    request_trace.annotate("selection.mode", selection.mode)
    request_trace.annotate("selection.template_id", selection.template_id)

    with request_trace.span("compile_template"):
        objective: Objective = objective_from_template(question, selection.template_id, selection.params, local_capabilities)
        initial_plan: Plan = compile_template(
            template_id=selection.template_id,
            params=selection.params,
            capability_model=local_capabilities,
            question=question,
            objective=objective,
            selection_mode=selection.mode,
        )

    with request_trace.span("executor_execute_total"):
        execution: ObjectiveExecutionResult = execute_from_plan(
            objective=objective,
            initial_plan=initial_plan,
            capability_model=local_capabilities,
            k8s=local_k8s,
            max_rounds=max_rounds,
            trace=request_trace,
        )

    with request_trace.span("compose_total"):
        if settings.memory_enabled and settings.memory_write_enabled:
            try:
                with request_trace.span("memory_write"):
                    persist_execution_evidence(
                        execution.all_evidence,
                        cluster_context=local_k8s.context.name,
                        run_id=settings.run_id,
                        trace=request_trace,
                    )
            except Exception as exc:
                if execution.round_bundles:
                    execution.round_bundles[-1].gaps.append(
                        {
                            "code": "MEMORY_WRITE_FAILED",
                            "message": str(exc),
                            "step_id": None,
                            "blocking": False,
                        }
                    )
        draft: FinalAnswer = compose_answer(objective, execution)
    remaining_ms = _remaining_budget_ms()
    request_trace.annotate("llm.rewrite.remaining_budget_ms", remaining_ms)
    if remaining_ms > 150:
        final_claim = maybe_rewrite_answer(
            question,
            draft.claim,
            timeout=max(0.1, min(float(settings.llm_rewrite_timeout_seconds), remaining_ms / 1000.0)),
            trace=request_trace,
        )
    else:
        final_claim = draft.claim
        request_trace.annotate("llm.rewrite.skipped_reason", "budget_exhausted")
    if final_claim != draft.claim:
        if hasattr(draft, "model_copy"):
            draft = draft.model_copy(update={"claim": final_claim})
        else:
            payload = draft.model_dump()
            payload["claim"] = final_claim
            draft = FinalAnswer(**payload)

    return {
        "question": question,
        "selection": selection.model_dump(),
        "objective": objective,
        "plan": initial_plan,
        "execution": execution,
        "draft": draft,
        "final": draft,
        "answer": draft.claim,
        "legacy_intent": operation_to_legacy_intent(objective.operation),
        "capabilities": local_capabilities,
        "catalog_snapshot": local_snapshot,
        "input_classification": input_cls.model_dump(),
        "normalized_query": normalized_query.model_dump(),
        "timing_ms": request_trace.to_dict(include_annotations=False).get("timing_ms", {}),
        "trace": request_trace.to_dict(include_annotations=True),
    }

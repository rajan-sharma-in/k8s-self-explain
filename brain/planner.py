from __future__ import annotations

import uuid
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .capability_model import ApiResourceCapability, ClusterCapabilityModel
from .catalog import CatalogSnapshot
from .config import settings
from .objective import Objective, ObjectiveOperation, ObjectiveScope, OutputContract, extract_objective
from .templates import get_template, template_ids, validate_template_params


class StepType(str, Enum):
    CAP_CHECK = "CAP_CHECK"
    RESOLVE = "RESOLVE"
    LIST = "LIST"
    GET = "GET"
    EVENTS = "EVENTS"
    LOGS = "LOGS"
    OWNER_CHAIN = "OWNER_CHAIN"
    RELATED = "RELATED"
    AGGREGATE = "AGGREGATE"
    SNAPSHOT = "SNAPSHOT"
    DIFF = "DIFF"
    CAPABILITIES = "CAPABILITIES"
    MEMORY_CHECK = "MEMORY_CHECK"
    MEMORY_SEARCH = "MEMORY_SEARCH"
    MEMORY_TIMELINE = "MEMORY_TIMELINE"
    LOG_PARSE = "LOG_PARSE"


STEP_TYPE_WHITELIST = {s.value for s in StepType}


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str
    step_type: StepType
    inputs: Dict[str, Any] = Field(default_factory=dict)
    expected_outputs: List[str] = Field(default_factory=list)
    stop_conditions: List[str] = Field(default_factory=list)


class ToolCall(BaseModel):
    """
    Backward-compatible alias for the old planner API.
    """

    model_config = ConfigDict(extra="allow")

    tool: str
    params: Dict[str, Any] = Field(default_factory=dict)
    description: Optional[str] = None


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    objective: Objective
    template_id: str
    steps: List[PlanStep] = Field(default_factory=list)
    planner_mode: str = "fallback"
    reasons: List[str] = Field(default_factory=list)


PLAN_DSL_SCHEMA: Dict[str, Any] = Plan.model_json_schema()


TEMPLATE_IDS = set(template_ids())

_TEMPLATE_ALIASES = {
    "EXISTS": "EXISTS_RESOURCE",
    "COUNT": "COUNT_RESOURCE",
    "LIST": "LIST_RESOURCE",
    "DESCRIBE": "DESCRIBE_RESOURCE",
    "DIAGNOSE_POD": "POD_DIAGNOSE",
    "DIFF": "DIFF_RESOURCE",
    "CAPABILITIES": "CAPABILITIES_REPORT",
    "WHAT_CHANGED": "DIFF_RESOURCE",
    "LB_PENDING": "SERVICE_DIAGNOSE_LB_PENDING",
    "RBAC_HELP": "RBAC_DENIED_HELP",
    "HOWTO": "HOWTO_GENERIC",
    "SEMANTIC_SEARCH": "SEMANTIC_SEARCH",
    "SIMILAR_INCIDENTS": "SIMILAR_INCIDENTS",
    "WHAT_CHANGED_RESOURCE": "WHAT_CHANGED_RESOURCE",
    "NAMESPACES_WITHOUT_PODS": "NAMESPACES_WITHOUT_PODS",
    "SERVICES_WITHOUT_ENDPOINTS": "SERVICES_WITHOUT_ENDPOINTS",
    "PODS_WITH_ANNOTATION": "PODS_WITH_ANNOTATION",
    "LOG_EXPLAIN": "LOG_EXPLAIN",
    "LOG_VALIDATE_POD": "LOG_VALIDATE_POD",
    "CLUSTER_HEALTH": "CLUSTER_HEALTH_SUMMARY",
    "NAMESPACE_HEALTH": "NAMESPACE_HEALTH_SUMMARY",
    "TOP_WARNINGS": "TOP_WARNINGS_EVENTS",
    "RBAC_ACCESS": "RBAC_ACCESS_REPORT",
    "PREREQUISITES": "PREREQUISITES_REPORT",
    "PODS_BAD": "PODS_BAD_SUMMARY",
    "WORKLOAD_NOT_READY": "WORKLOAD_NOT_READY_SUMMARY",
    "JOB_FAILURES": "JOB_CRONJOB_FAILURES",
    "SERVICE_DIAGNOSE": "SERVICE_DIAGNOSE",
    "INGRESS_DIAGNOSE": "INGRESS_DIAGNOSE",
    "LB_PENDING_DIAGNOSE": "LB_PENDING_DIAGNOSE",
    "DNS_DIAGNOSE": "DNS_DIAGNOSE",
    "NETWORKPOLICY_IMPACT": "NETWORKPOLICY_IMPACT",
    "PVC_PENDING_DIAGNOSE": "PVC_PENDING_DIAGNOSE",
    "PV_BINDING_SUMMARY": "PV_BINDING_SUMMARY",
    "VOLUME_MOUNT_ERRORS": "VOLUME_MOUNT_ERRORS",
    "IMAGE_PULL_ERRORS": "IMAGE_PULL_ERRORS",
    "SECRETS_INVENTORY": "SECRETS_INVENTORY",
    "SERVICEACCOUNT_PERMISSIONS": "SERVICEACCOUNT_PERMISSIONS",
    "CONFIG_CHANGE_SUMMARY": "CONFIG_CHANGE_SUMMARY",
    "RECENT_CHANGES_FEED": "RECENT_CHANGES_FEED",
    "KUBECTL_OUTPUT_EXPLAIN": "KUBECTL_OUTPUT_EXPLAIN",
    "YAML_REVIEW": "YAML_REVIEW",
    "ROOT_CAUSE_PATTERNS": "ROOT_CAUSE_PATTERNS",
    "RUNBOOK_SUGGEST": "RUNBOOK_SUGGEST",
}


_OPERATION_BY_TEMPLATE = {
    "CLUSTER_HEALTH_SUMMARY": ObjectiveOperation.DESCRIBE,
    "NAMESPACE_HEALTH_SUMMARY": ObjectiveOperation.DESCRIBE,
    "TOP_WARNINGS_EVENTS": ObjectiveOperation.DESCRIBE,
    "RBAC_ACCESS_REPORT": ObjectiveOperation.CAPABILITIES,
    "PREREQUISITES_REPORT": ObjectiveOperation.CAPABILITIES,
    "EXISTS_RESOURCE": ObjectiveOperation.EXISTS,
    "COUNT_RESOURCE": ObjectiveOperation.COUNT,
    "LIST_RESOURCE": ObjectiveOperation.LIST,
    "DESCRIBE_RESOURCE": ObjectiveOperation.DESCRIBE,
    "PODS_BAD_SUMMARY": ObjectiveOperation.COUNT,
    "POD_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "WORKLOAD_NOT_READY_SUMMARY": ObjectiveOperation.DESCRIBE,
    "DIAGNOSE_WORKLOAD": ObjectiveOperation.DIAGNOSE,
    "JOB_CRONJOB_FAILURES": ObjectiveOperation.DESCRIBE,
    "HPA_STATUS": ObjectiveOperation.DESCRIBE,
    "SERVICE_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "INGRESS_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "DNS_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "NETWORKPOLICY_IMPACT": ObjectiveOperation.DESCRIBE,
    "LB_PENDING_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "PVC_PENDING_DIAGNOSE": ObjectiveOperation.DIAGNOSE,
    "PV_BINDING_SUMMARY": ObjectiveOperation.DESCRIBE,
    "VOLUME_MOUNT_ERRORS": ObjectiveOperation.DESCRIBE,
    "SERVICE_DIAGNOSE_LB_PENDING": ObjectiveOperation.DIAGNOSE,
    "DEPLOYMENT_ROLLOUT_STATUS": ObjectiveOperation.DESCRIBE,
    "EVENT_SUMMARY": ObjectiveOperation.DESCRIBE,
    "IMAGE_PULL_ERRORS": ObjectiveOperation.DESCRIBE,
    "SECRETS_INVENTORY": ObjectiveOperation.COUNT,
    "SERVICEACCOUNT_PERMISSIONS": ObjectiveOperation.DESCRIBE,
    "DIFF_RESOURCE": ObjectiveOperation.DIFF,
    "CONFIG_CHANGE_SUMMARY": ObjectiveOperation.SEMANTIC_SEARCH,
    "RECENT_CHANGES_FEED": ObjectiveOperation.SEMANTIC_SEARCH,
    "RBAC_DENIED_HELP": ObjectiveOperation.HOWTO,
    "HOWTO_GENERIC": ObjectiveOperation.HOWTO,
    "CAPABILITIES_REPORT": ObjectiveOperation.CAPABILITIES,
    "SEMANTIC_SEARCH": ObjectiveOperation.SEMANTIC_SEARCH,
    "SIMILAR_INCIDENTS": ObjectiveOperation.SEMANTIC_SEARCH,
    "KUBECTL_OUTPUT_EXPLAIN": ObjectiveOperation.DIAGNOSE,
    "YAML_REVIEW": ObjectiveOperation.DIAGNOSE,
    "ROOT_CAUSE_PATTERNS": ObjectiveOperation.SEMANTIC_SEARCH,
    "RUNBOOK_SUGGEST": ObjectiveOperation.HOWTO,
    "WHAT_CHANGED_RESOURCE": ObjectiveOperation.DIFF,
    "NAMESPACES_WITHOUT_PODS": ObjectiveOperation.COUNT,
    "SERVICES_WITHOUT_ENDPOINTS": ObjectiveOperation.LIST,
    "PODS_WITH_ANNOTATION": ObjectiveOperation.LIST,
    "LOG_EXPLAIN": ObjectiveOperation.DIAGNOSE,
    "LOG_VALIDATE_POD": ObjectiveOperation.DIAGNOSE,
}


def _normalize_template_id(template_id: str) -> str:
    token = str(template_id or "").strip().upper()
    token = _TEMPLATE_ALIASES.get(token, token)
    if token not in TEMPLATE_IDS:
        return "DESCRIBE_RESOURCE"
    return token


def _mk_step(
    step_type: StepType,
    *,
    inputs: Optional[Dict[str, Any]] = None,
    expected_outputs: Optional[List[str]] = None,
    stop_conditions: Optional[List[str]] = None,
) -> PlanStep:
    return PlanStep(
        step_id=str(uuid.uuid4()),
        step_type=step_type,
        inputs=inputs or {},
        expected_outputs=expected_outputs or [],
        stop_conditions=stop_conditions or [],
    )


def _is_namespaced_kind(kind: str, capability_model: ClusterCapabilityModel) -> bool:
    resource = capability_model.resource_for_kind(kind)
    if resource is not None:
        return bool(resource.namespaced)
    crd = capability_model.crd_for_kind(kind)
    if crd is not None:
        return str(crd.scope).lower() == "namespaced"
    return True


def _canonical_kind(kind_ref: Optional[str], capability_model: ClusterCapabilityModel) -> Optional[str]:
    if not kind_ref:
        return None
    return capability_model.resolve_kind_aliases(kind_ref) or kind_ref


def objective_from_template(
    question: str,
    template_id: str,
    params: Dict[str, Any],
    capability_model: ClusterCapabilityModel,
) -> Objective:
    normalized_template = _normalize_template_id(template_id)
    operation = _OPERATION_BY_TEMPLATE.get(normalized_template, ObjectiveOperation.DESCRIBE)

    kind = _canonical_kind(params.get("kind_ref"), capability_model)
    target_kinds: List[str] = [kind] if kind and normalized_template != "CAPABILITIES_REPORT" else []

    namespace = params.get("namespace")
    name = params.get("name")
    if isinstance(namespace, str):
        namespace = namespace.strip() or None
    if isinstance(name, str):
        name = name.strip() or None

    scope = ObjectiveScope(namespace=namespace, name=name, cluster_wide=namespace is None)
    output_contract = OutputContract(
        exact_required=operation in {ObjectiveOperation.EXISTS, ObjectiveOperation.COUNT, ObjectiveOperation.DIFF},
        cite_required=True,
        must_report_missing=True,
    )
    constraints: Dict[str, Any] = {
        "groupby": params.get("groupby"),
        "label_selector": params.get("label_selector"),
        "field_selector": params.get("field_selector"),
        "time_window": params.get("time_window"),
        "query_text": params.get("query_text") or params.get("incident_text"),
        "raw_question": question,
        "template_id": normalized_template,
        "selection_params": dict(params or {}),
    }

    return Objective(
        operation=operation,
        target_kinds=target_kinds,
        scope=scope,
        constraints=constraints,
        output_contract=output_contract,
        question=question,
        normalized_question=" ".join(question.strip().lower().split()),
    )


def _scope_namespace(
    params: Dict[str, Any],
    objective: Objective,
) -> Optional[str]:
    namespace = params.get("namespace")
    if namespace in ("", None):
        namespace = objective.scope.namespace
    scope = params.get("scope")
    if scope in {"*", "cluster"} and not namespace:
        return "*"
    if namespace in (None, ""):
        return "*"
    return str(namespace)


def compile_template(
    template_id: str,
    params: Dict[str, Any],
    capability_model: ClusterCapabilityModel,
    *,
    question: str = "",
    objective: Optional[Objective] = None,
    selection_mode: str = "fallback",
) -> Plan:
    normalized_template = _normalize_template_id(template_id)
    template_spec = get_template(normalized_template)
    if objective is None:
        objective = objective_from_template(question, normalized_template, params, capability_model)
    allowed_props = set(((template_spec.param_schema or {}).get("properties") or {}).keys()) if template_spec else set()
    required_props = set(((template_spec.param_schema or {}).get("required") or [])) if template_spec else set()
    sanitized_params = dict(params or {})
    if "raw_text" in allowed_props and not sanitized_params.get("raw_text") and sanitized_params.get("raw_input"):
        sanitized_params["raw_text"] = sanitized_params.get("raw_input")
    if "raw_input" in allowed_props and not sanitized_params.get("raw_input") and sanitized_params.get("raw_text"):
        sanitized_params["raw_input"] = sanitized_params.get("raw_text")
    if "kind_ref" in required_props and not sanitized_params.get("kind_ref"):
        if objective.target_kinds:
            sanitized_params["kind_ref"] = objective.target_kinds[0]
        else:
            sanitized_params["kind_ref"] = "Pod"
    if "namespace" in required_props and not sanitized_params.get("namespace"):
        sanitized_params["namespace"] = objective.scope.namespace or "*"
    if "query_text" in required_props and not sanitized_params.get("query_text"):
        sanitized_params["query_text"] = question or objective.question
    if "incident_text" in required_props and not sanitized_params.get("incident_text"):
        sanitized_params["incident_text"] = question or objective.question
    if "raw_text" in required_props and not sanitized_params.get("raw_text"):
        sanitized_params["raw_text"] = question or objective.question
    if "raw_input" in required_props and not sanitized_params.get("raw_input"):
        sanitized_params["raw_input"] = question or objective.question
    if allowed_props:
        sanitized_params = {k: v for k, v in sanitized_params.items() if k in allowed_props}
    _, param_errors = validate_template_params(normalized_template, sanitized_params)
    if param_errors:
        raise ValueError(f"template params invalid for {normalized_template}: {'; '.join(param_errors)}")
    params = sanitized_params

    steps: List[PlanStep] = []
    reasons: List[str] = [f"compiled from template {normalized_template}"]

    if normalized_template in {"SEMANTIC_SEARCH", "SIMILAR_INCIDENTS"}:
        query_text = params.get("query_text") or params.get("incident_text") or question
        filters = params.get("filters") if isinstance(params.get("filters"), dict) else {}
        if params.get("kind_ref") and not filters.get("kind_ref"):
            filters["kind_ref"] = params.get("kind_ref")
        if params.get("namespace") and not filters.get("namespace"):
            filters["namespace"] = params.get("namespace")
        if params.get("name") and not filters.get("name"):
            filters["name"] = params.get("name")
        steps.append(
            _mk_step(
                StepType.MEMORY_CHECK,
                inputs={"query_text": query_text},
                expected_outputs=["memory.status"],
                stop_conditions=["STOP_IF_MEMORY_NOT_READY"],
            )
        )
        steps.append(
            _mk_step(
                StepType.MEMORY_SEARCH,
                inputs={
                    "query_text": query_text,
                    "filters": filters,
                    "time_window": params.get("time_window"),
                    "top_k": int(params.get("top_k", 6)),
                },
                expected_outputs=["memory.hits"],
                stop_conditions=["STOP_AFTER_MEMORY_SEARCH"],
            )
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template in {"RBAC_ACCESS_REPORT", "PREREQUISITES_REPORT"}:
        steps.append(
            _mk_step(
                StepType.CAPABILITIES,
                inputs={"scope": "cluster"},
                expected_outputs=["coverage.report", "prerequisites.report"],
                stop_conditions=["STOP_AFTER_CAPABILITIES"],
            )
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "CLUSTER_HEALTH_SUMMARY":
        since_seconds = int(params.get("since_seconds") or 3600)
        steps.extend(
            [
                _mk_step(StepType.CAPABILITIES, inputs={"scope": "cluster"}, expected_outputs=["coverage.report"], stop_conditions=[]),
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Pod", "namespace": "*", "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "FILTER_BAD_PODS", "kind": "Pod", "namespace": "*"}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Node", "supported": capability_model.is_kind_supported("Node")}, expected_outputs=["capability.supported"], stop_conditions=[]),
                _mk_step(StepType.LIST, inputs={"kind": "Node", "namespace": "*", "limit": int(params.get("limit", 500))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "NODE_CONDITIONS_SUMMARY", "kind": "Node", "namespace": "*"}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": "*", "limit": int(params.get("top_k", 200)), "since_seconds": since_seconds}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "NAMESPACE_HEALTH_SUMMARY":
        namespace = str(params.get("namespace") or objective.scope.namespace or "*")
        since_seconds = int(params.get("since_seconds") or 3600)
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Pod", "namespace": namespace, "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "FILTER_BAD_PODS", "kind": "Pod", "namespace": namespace}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": namespace, "limit": int(params.get("top_k", 200)), "since_seconds": since_seconds}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "TOP_WARNINGS_EVENTS":
        namespace = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": namespace, "limit": int(params.get("top_k", 200)), "since_seconds": int(params.get("since_seconds") or 3600)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "PODS_BAD_SUMMARY":
        namespace = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Pod", "namespace": namespace, "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "FILTER_BAD_PODS", "kind": "Pod", "namespace": namespace}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "NAMESPACES_WITHOUT_PODS":
        steps.extend(
            [
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": "Namespace", "supported": capability_model.is_kind_supported("Namespace")},
                    expected_outputs=["capability.supported"],
                    stop_conditions=["STOP_IF_UNSUPPORTED"],
                ),
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")},
                    expected_outputs=["capability.supported"],
                    stop_conditions=["STOP_IF_UNSUPPORTED"],
                ),
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": "Namespace", "namespace": "*", "limit": int(params.get("limit", 500))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": "Pod", "namespace": "*", "limit": int(params.get("limit", 1000))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={"operation": "SET_DIFF", "left_kind": "Namespace", "right_kind": "Pod", "groupby": "namespace"},
                    expected_outputs=["resource.aggregate"],
                    stop_conditions=["STOP_AFTER_SUMMARY"],
                ),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "SERVICES_WITHOUT_ENDPOINTS":
        endpoint_kind = "EndpointSlice" if capability_model.is_kind_supported("EndpointSlice") else "Endpoints"
        endpoint_supported = capability_model.is_kind_supported(endpoint_kind)
        steps.extend(
            [
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": "Service", "supported": capability_model.is_kind_supported("Service")},
                    expected_outputs=["capability.supported"],
                    stop_conditions=["STOP_IF_UNSUPPORTED"],
                ),
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": endpoint_kind, "supported": endpoint_supported},
                    expected_outputs=["capability.supported"],
                    stop_conditions=["STOP_IF_UNSUPPORTED"],
                ),
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": "Service", "namespace": "*", "limit": int(params.get("limit", 1000))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": endpoint_kind, "namespace": "*", "limit": int(params.get("limit", 1000))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={"operation": "JOIN_SERVICE_ENDPOINTS", "endpoint_kind": endpoint_kind},
                    expected_outputs=["resource.aggregate"],
                    stop_conditions=["STOP_AFTER_SUMMARY"],
                ),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "PODS_WITH_ANNOTATION":
        annotation_key = str(params.get("annotation_key") or "").strip()
        if not annotation_key:
            raise ValueError("template params invalid for PODS_WITH_ANNOTATION: missing required field: annotation_key")
        namespace = params.get("namespace")
        if isinstance(namespace, str):
            namespace = namespace.strip() or None
        steps.extend(
            [
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")},
                    expected_outputs=["capability.supported"],
                    stop_conditions=["STOP_IF_UNSUPPORTED"],
                ),
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": "Pod", "namespace": namespace or "*", "limit": int(params.get("limit", 1000))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={
                        "operation": "FILTER_ANNOTATION",
                        "kind": "Pod",
                        "namespace": namespace or "*",
                        "annotation_key": annotation_key,
                        "annotation_value": params.get("annotation_value"),
                    },
                    expected_outputs=["resource.aggregate"],
                    stop_conditions=["STOP_AFTER_SUMMARY"],
                ),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "LOG_EXPLAIN":
        raw_input = str(params.get("raw_text") or params.get("raw_input") or question or "").strip()
        if not raw_input:
            raise ValueError("template params invalid for LOG_EXPLAIN: missing required field: raw_input")
        steps.append(
            _mk_step(
                StepType.LOG_PARSE,
                inputs={"raw_input": raw_input, "kind": params.get("kind_ref"), "namespace": params.get("namespace"), "name": params.get("name")},
                expected_outputs=["log.parse"],
                stop_conditions=[],
            )
        )
        if settings.memory_enabled:
            steps.append(
                _mk_step(
                    StepType.MEMORY_CHECK,
                    inputs={"query_text": raw_input[:280]},
                    expected_outputs=["memory.status"],
                    stop_conditions=[],
                )
            )
            steps.append(
                _mk_step(
                    StepType.MEMORY_SEARCH,
                    inputs={
                        "query_text": params.get("query_text") or raw_input[:280],
                        "time_window": params.get("time_window") or "7d",
                        "top_k": int(params.get("top_k") or settings.memory_top_k),
                        "filters": {
                            "kind_ref": params.get("kind_ref"),
                            "namespace": params.get("namespace"),
                            "name": params.get("name"),
                        },
                    },
                    expected_outputs=["memory.hits"],
                    stop_conditions=[],
                )
            )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "LOG_VALIDATE_POD":
        raw_input = str(params.get("raw_text") or params.get("raw_input") or question or "").strip()
        if not raw_input:
            raise ValueError("template params invalid for LOG_VALIDATE_POD: missing required field: raw_input")
        kind = _canonical_kind(params.get("kind_ref"), capability_model) or "Pod"
        namespace = params.get("namespace")
        name = params.get("name")
        if isinstance(namespace, str):
            namespace = namespace.strip() or None
        if isinstance(name, str):
            name = name.strip() or None
        steps.extend(
            [
                _mk_step(
                    StepType.LOG_PARSE,
                    inputs={"raw_input": raw_input, "kind": kind, "namespace": namespace, "name": name},
                    expected_outputs=["log.parse"],
                    stop_conditions=[],
                ),
            ]
        )
        if settings.memory_enabled:
            steps.extend(
                [
                    _mk_step(
                        StepType.MEMORY_CHECK,
                        inputs={"query_text": raw_input[:280]},
                        expected_outputs=["memory.status"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.MEMORY_SEARCH,
                        inputs={
                            "query_text": raw_input[:280],
                            "time_window": params.get("time_window") or "7d",
                            "top_k": int(params.get("top_k") or settings.memory_top_k),
                            "filters": {"kind_ref": kind, "namespace": namespace, "name": name},
                        },
                        expected_outputs=["memory.hits"],
                        stop_conditions=[],
                    ),
                ]
            )
        steps.append(
            _mk_step(
                StepType.CAP_CHECK,
                inputs={"kind": kind, "supported": capability_model.is_kind_supported(kind)},
                expected_outputs=["capability.supported"],
                stop_conditions=["STOP_IF_UNSUPPORTED"],
            )
        )
        if name and namespace in (None, "*") and _is_namespaced_kind(kind, capability_model):
            steps.append(
                _mk_step(
                    StepType.RESOLVE,
                    inputs={"kind": kind, "name": name, "namespace": None},
                    expected_outputs=["resource.resolve"],
                    stop_conditions=["STOP_IF_AMBIGUOUS_OR_NOT_FOUND"],
                )
            )
        steps.extend(
            [
                _mk_step(
                    StepType.GET,
                    inputs={"kind": kind, "namespace": namespace, "name": name},
                    expected_outputs=["resource.object", "resource.status"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.EVENTS,
                    inputs={"kind": kind, "namespace": namespace, "name": name, "limit": 30},
                    expected_outputs=["events.recent"],
                    stop_conditions=[],
                ),
                _mk_step(
                    StepType.LOGS,
                    inputs={"kind": "Pod", "namespace": namespace, "name": name, "lines": 120},
                    expected_outputs=["logs.tail"],
                    stop_conditions=[],
                ),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "WORKLOAD_NOT_READY_SUMMARY":
        ns = params.get("namespace") or "*"
        for wk in ["Deployment", "StatefulSet", "DaemonSet"]:
            steps.append(
                _mk_step(
                    StepType.CAP_CHECK,
                    inputs={"kind": wk, "supported": capability_model.is_kind_supported(wk)},
                    expected_outputs=["capability.supported"],
                    stop_conditions=[],
                )
            )
            steps.append(
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": wk, "namespace": ns, "limit": int(params.get("limit", 500))},
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                )
            )
            steps.append(
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={"operation": "WORKLOAD_READINESS_SUMMARY", "kind": wk, "namespace": ns},
                    expected_outputs=["resource.aggregate"],
                    stop_conditions=[],
                )
            )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "JOB_CRONJOB_FAILURES":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Job", "supported": capability_model.is_kind_supported("Job")}, expected_outputs=["capability.supported"], stop_conditions=[]),
                _mk_step(StepType.LIST, inputs={"kind": "Job", "namespace": ns, "limit": int(params.get("limit", 500))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "JOB_FAILURE_SUMMARY", "kind": "Job", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "CronJob", "supported": capability_model.is_kind_supported("CronJob")}, expected_outputs=["capability.supported"], stop_conditions=[]),
                _mk_step(StepType.LIST, inputs={"kind": "CronJob", "namespace": ns, "limit": int(params.get("limit", 500))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "CRONJOB_FAILURE_SUMMARY", "kind": "CronJob", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": ns, "limit": int(params.get("top_k", 200)), "since_seconds": int(params.get("since_seconds") or 86400)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "HPA_STATUS":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "HorizontalPodAutoscaler", "supported": capability_model.is_kind_supported("HorizontalPodAutoscaler")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "HorizontalPodAutoscaler", "namespace": ns, "limit": int(params.get("limit", 300))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "HPA_STATUS_SUMMARY", "kind": "HorizontalPodAutoscaler", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.CAPABILITIES, inputs={"scope": "cluster"}, expected_outputs=["coverage.report"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template in {"SERVICE_DIAGNOSE", "LB_PENDING_DIAGNOSE"}:
        ns = params.get("namespace") or "*"
        name = params.get("name")
        endpoint_kind = "EndpointSlice" if capability_model.is_kind_supported("EndpointSlice") else "Endpoints"
        steps.append(_mk_step(StepType.CAP_CHECK, inputs={"kind": "Service", "supported": capability_model.is_kind_supported("Service")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]))
        if name:
            if ns in (None, "*"):
                steps.append(_mk_step(StepType.RESOLVE, inputs={"kind": "Service", "name": name, "namespace": None}, expected_outputs=["resource.resolve"], stop_conditions=[]))
            steps.append(_mk_step(StepType.GET, inputs={"kind": "Service", "namespace": ns, "name": name}, expected_outputs=["resource.object"], stop_conditions=[]))
        else:
            steps.append(_mk_step(StepType.LIST, inputs={"kind": "Service", "namespace": ns, "limit": int(params.get("limit", 500))}, expected_outputs=["resource.list"], stop_conditions=[]))
        steps.extend(
            [
                _mk_step(StepType.LIST, inputs={"kind": endpoint_kind, "namespace": ns, "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "SERVICE_ENDPOINTS_FOR_NAME", "endpoint_kind": endpoint_kind, "name": name, "namespace": ns, "lb_pending_only": normalized_template == "LB_PENDING_DIAGNOSE"}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Service", "namespace": ns, "name": name, "limit": 40, "since_seconds": int(params.get("since_seconds") or 3600)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.RELATED, inputs={"kind": "Service", "namespace": ns, "name": name}, expected_outputs=["resource.related"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "INGRESS_DIAGNOSE":
        ns = params.get("namespace") or "*"
        name = params.get("name")
        steps.append(_mk_step(StepType.CAP_CHECK, inputs={"kind": "Ingress", "supported": capability_model.is_kind_supported("Ingress")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]))
        if name:
            if ns in (None, "*"):
                steps.append(_mk_step(StepType.RESOLVE, inputs={"kind": "Ingress", "name": name, "namespace": None}, expected_outputs=["resource.resolve"], stop_conditions=[]))
            steps.append(_mk_step(StepType.GET, inputs={"kind": "Ingress", "namespace": ns, "name": name}, expected_outputs=["resource.object"], stop_conditions=[]))
            steps.append(_mk_step(StepType.RELATED, inputs={"kind": "Ingress", "namespace": ns, "name": name}, expected_outputs=["resource.related"], stop_conditions=[]))
        else:
            steps.append(_mk_step(StepType.LIST, inputs={"kind": "Ingress", "namespace": ns, "limit": int(params.get("limit", 300))}, expected_outputs=["resource.list"], stop_conditions=[]))
        steps.extend(
            [
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": ns, "limit": int(params.get("top_k", 200)), "since_seconds": int(params.get("since_seconds") or 3600)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "DNS_DIAGNOSE":
        ns = params.get("namespace") or "kube-system"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Pod", "namespace": ns, "limit": int(params.get("limit", 200))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "FILTER_BAD_PODS", "kind": "Pod", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": ns, "limit": int(params.get("top_k", 120)), "since_seconds": int(params.get("since_seconds") or 3600)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "NETWORKPOLICY_IMPACT":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "NetworkPolicy", "supported": capability_model.is_kind_supported("NetworkPolicy")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "NetworkPolicy", "namespace": ns, "limit": int(params.get("limit", 400))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.RELATED, inputs={"kind": "NetworkPolicy", "namespace": ns, "name": params.get("name")}, expected_outputs=["resource.related"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "NETWORKPOLICY_SUMMARY", "kind": "NetworkPolicy", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "PVC_PENDING_DIAGNOSE":
        ns = params.get("namespace") or "*"
        name = params.get("name")
        kind = "PersistentVolumeClaim"
        steps.append(_mk_step(StepType.CAP_CHECK, inputs={"kind": kind, "supported": capability_model.is_kind_supported(kind)}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]))
        if name:
            if ns in (None, "*"):
                steps.append(_mk_step(StepType.RESOLVE, inputs={"kind": kind, "name": name, "namespace": None}, expected_outputs=["resource.resolve"], stop_conditions=[]))
            steps.append(_mk_step(StepType.GET, inputs={"kind": kind, "namespace": ns, "name": name}, expected_outputs=["resource.object"], stop_conditions=[]))
            steps.append(_mk_step(StepType.EVENTS, inputs={"kind": kind, "namespace": ns, "name": name, "limit": 40}, expected_outputs=["events.recent"], stop_conditions=[]))
            steps.append(_mk_step(StepType.RELATED, inputs={"kind": kind, "namespace": ns, "name": name}, expected_outputs=["resource.related"], stop_conditions=[]))
        else:
            steps.append(_mk_step(StepType.LIST, inputs={"kind": kind, "namespace": ns, "limit": int(params.get("limit", 500))}, expected_outputs=["resource.list"], stop_conditions=[]))
        steps.append(_mk_step(StepType.AGGREGATE, inputs={"operation": "PVC_PENDING_SUMMARY", "kind": kind, "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]))
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "PV_BINDING_SUMMARY":
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "PersistentVolume", "supported": capability_model.is_kind_supported("PersistentVolume")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "PersistentVolume", "namespace": "*", "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "PV_BINDING_SUMMARY", "kind": "PersistentVolume", "namespace": "*"}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "VOLUME_MOUNT_ERRORS":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": ns, "limit": int(params.get("top_k", 300)), "since_seconds": int(params.get("since_seconds") or 86400)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "VOLUME_RELATED_EVENT_FILTER", "top_k": int(params.get("top_k", 30))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "IMAGE_PULL_ERRORS":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Pod", "supported": capability_model.is_kind_supported("Pod")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Pod", "namespace": ns, "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "IMAGE_PULL_ERROR_SUMMARY", "kind": "Pod", "namespace": ns}, expected_outputs=["resource.aggregate"], stop_conditions=[]),
                _mk_step(StepType.EVENTS, inputs={"kind": "Event", "namespace": ns, "limit": int(params.get("top_k", 300)), "since_seconds": int(params.get("since_seconds") or 86400)}, expected_outputs=["events.recent"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "TOP_EVENT_REASONS", "top_k": int(params.get("top_k", 10))}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "SECRETS_INVENTORY":
        ns = params.get("namespace") or "*"
        steps.extend(
            [
                _mk_step(StepType.CAP_CHECK, inputs={"kind": "Secret", "supported": capability_model.is_kind_supported("Secret")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]),
                _mk_step(StepType.LIST, inputs={"kind": "Secret", "namespace": ns, "limit": int(params.get("limit", 1000))}, expected_outputs=["resource.list"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "COUNT", "kind": "Secret", "namespace": ns, "groupby": "namespace"}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "SERVICEACCOUNT_PERMISSIONS":
        ns = params.get("namespace") or "*"
        name = params.get("name")
        steps.append(_mk_step(StepType.CAP_CHECK, inputs={"kind": "ServiceAccount", "supported": capability_model.is_kind_supported("ServiceAccount")}, expected_outputs=["capability.supported"], stop_conditions=["STOP_IF_UNSUPPORTED"]))
        if name:
            if ns in (None, "*"):
                steps.append(_mk_step(StepType.RESOLVE, inputs={"kind": "ServiceAccount", "name": name, "namespace": None}, expected_outputs=["resource.resolve"], stop_conditions=[]))
            steps.append(_mk_step(StepType.GET, inputs={"kind": "ServiceAccount", "namespace": ns, "name": name}, expected_outputs=["resource.object"], stop_conditions=[]))
        else:
            steps.append(_mk_step(StepType.LIST, inputs={"kind": "ServiceAccount", "namespace": ns, "limit": int(params.get("limit", 250))}, expected_outputs=["resource.list"], stop_conditions=[]))
        steps.extend(
            [
                _mk_step(StepType.CAPABILITIES, inputs={"scope": "cluster"}, expected_outputs=["coverage.report"], stop_conditions=[]),
                _mk_step(StepType.AGGREGATE, inputs={"operation": "SERVICEACCOUNT_PERMISSIONS_SUMMARY", "namespace": ns, "name": name}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]),
            ]
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template in {"CONFIG_CHANGE_SUMMARY", "RECENT_CHANGES_FEED", "ROOT_CAUSE_PATTERNS"}:
        query_text = params.get("query_text") or params.get("incident_text") or question or "changes"
        steps.append(_mk_step(StepType.MEMORY_CHECK, inputs={"query_text": query_text}, expected_outputs=["memory.status"], stop_conditions=["STOP_IF_MEMORY_NOT_READY"]))
        if normalized_template == "RECENT_CHANGES_FEED":
            steps.append(_mk_step(StepType.MEMORY_TIMELINE, inputs={"kind": params.get("kind_ref") or "Pod", "namespace": params.get("namespace"), "name": params.get("name") or "", "time_window": params.get("time_window") or "7d", "last_n": int(params.get("top_k") or 20)}, expected_outputs=["memory.timeline"], stop_conditions=[]))
            steps.append(_mk_step(StepType.AGGREGATE, inputs={"operation": "CHANGE_FEED", "top_k": int(params.get("top_k") or 20)}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]))
        else:
            if normalized_template == "ROOT_CAUSE_PATTERNS":
                query_text = "CrashLoopBackOff OR ImagePullBackOff OR OOMKilled OR FailedScheduling"
            steps.append(_mk_step(StepType.MEMORY_SEARCH, inputs={"query_text": query_text, "filters": params.get("filters") if isinstance(params.get("filters"), dict) else {}, "time_window": params.get("time_window") or "7d", "top_k": int(params.get("top_k") or 20)}, expected_outputs=["memory.hits"], stop_conditions=[]))
            agg_op = "CHANGE_SUMMARY" if normalized_template == "CONFIG_CHANGE_SUMMARY" else "ROOT_CAUSE_PATTERNS"
            steps.append(_mk_step(StepType.AGGREGATE, inputs={"operation": agg_op, "top_k": int(params.get("top_k") or 20)}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]))
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "RUNBOOK_SUGGEST":
        incident_text = params.get("incident_text") or params.get("query_text")
        steps.append(_mk_step(StepType.CAPABILITIES, inputs={"scope": "cluster"}, expected_outputs=["coverage.report"], stop_conditions=[]))
        if incident_text and settings.memory_enabled:
            steps.append(_mk_step(StepType.MEMORY_CHECK, inputs={"query_text": incident_text}, expected_outputs=["memory.status"], stop_conditions=[]))
            steps.append(_mk_step(StepType.MEMORY_SEARCH, inputs={"query_text": incident_text, "time_window": params.get("time_window") or "7d", "top_k": int(params.get("top_k") or settings.memory_top_k)}, expected_outputs=["memory.hits"], stop_conditions=[]))
        steps.append(_mk_step(StepType.AGGREGATE, inputs={"operation": "RUNBOOK_SUGGEST", "incident_text": incident_text}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]))
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template in {"KUBECTL_OUTPUT_EXPLAIN", "YAML_REVIEW"}:
        raw_input = str(params.get("raw_text") or params.get("raw_input") or question or "").strip()
        if not raw_input:
            raise ValueError(f"template params invalid for {normalized_template}: missing required field: raw_text")
        steps.append(_mk_step(StepType.LOG_PARSE, inputs={"raw_input": raw_input, "kind": params.get("kind_ref"), "namespace": params.get("namespace"), "name": params.get("name")}, expected_outputs=["log.parse"], stop_conditions=[]))
        if normalized_template == "YAML_REVIEW":
            steps.append(_mk_step(StepType.CAPABILITIES, inputs={"scope": "cluster"}, expected_outputs=["coverage.report"], stop_conditions=[]))
        agg_op = "YAML_REVIEW_SUMMARY" if normalized_template == "YAML_REVIEW" else "KUBECTL_OUTPUT_SUMMARY"
        steps.append(_mk_step(StepType.AGGREGATE, inputs={"operation": agg_op, "raw_input": raw_input}, expected_outputs=["resource.aggregate"], stop_conditions=["STOP_AFTER_SUMMARY"]))
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template == "WHAT_CHANGED_RESOURCE":
        kind = _canonical_kind(params.get("kind_ref"), capability_model) or "Pod"
        namespace = params.get("namespace")
        name = params.get("name")
        if isinstance(namespace, str):
            namespace = namespace.strip() or None
        if isinstance(name, str):
            name = name.strip() or None
        if not name:
            raise ValueError("template params invalid for WHAT_CHANGED_RESOURCE: missing required field: name")

        steps.append(
            _mk_step(
                StepType.MEMORY_CHECK,
                inputs={"query_text": f"history for {kind} {name}"},
                expected_outputs=["memory.status"],
                stop_conditions=["STOP_IF_MEMORY_NOT_READY"],
            )
        )
        supported = capability_model.is_kind_supported(kind)
        steps.append(
            _mk_step(
                StepType.CAP_CHECK,
                inputs={"kind": kind, "supported": supported},
                expected_outputs=["capability.supported"],
                stop_conditions=["STOP_IF_UNSUPPORTED"],
            )
        )
        needs_resolve = bool(name) and namespace in (None, "*") and _is_namespaced_kind(kind, capability_model)
        if needs_resolve:
            steps.append(
                _mk_step(
                    StepType.RESOLVE,
                    inputs={"kind": kind, "name": name, "namespace": None},
                    expected_outputs=["resource.resolve"],
                    stop_conditions=["STOP_IF_AMBIGUOUS_OR_NOT_FOUND"],
                )
            )
        steps.append(
            _mk_step(
                StepType.MEMORY_TIMELINE,
                inputs={
                    "kind": kind,
                    "namespace": namespace,
                    "name": name,
                    "time_window": params.get("time_window") or "1d",
                    "last_n": int(params.get("last_n", 2)),
                },
                expected_outputs=["memory.timeline"],
                stop_conditions=[],
            )
        )
        steps.append(
            _mk_step(
                StepType.DIFF,
                inputs={"kind": kind, "namespace": namespace, "name": name, "from_memory_timeline": True},
                expected_outputs=["resource.diff"],
                stop_conditions=["STOP_AFTER_DIFF"],
            )
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    if normalized_template in {"CAPABILITIES_REPORT", "RBAC_DENIED_HELP", "HOWTO_GENERIC"}:
        steps.append(
            _mk_step(
                StepType.CAPABILITIES,
                inputs={"scope": "cluster"},
                expected_outputs=["coverage.report", "prerequisites.report"],
                stop_conditions=["STOP_AFTER_CAPABILITIES"],
            )
        )
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    kind = _canonical_kind(params.get("kind_ref"), capability_model)
    if not kind:
        kind = objective.target_kinds[0] if objective.target_kinds else "Pod"

    supported = capability_model.is_kind_supported(kind)
    steps.append(
        _mk_step(
            StepType.CAP_CHECK,
            inputs={"kind": kind, "supported": supported},
            expected_outputs=["capability.supported"],
            stop_conditions=["STOP_IF_UNSUPPORTED"],
        )
    )
    if not supported:
        reasons.append("kind not supported by API discovery")
        return Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=normalized_template,
            steps=steps,
            planner_mode=selection_mode,
            reasons=reasons,
        )

    namespace = _scope_namespace(params, objective)
    name = params.get("name") or objective.scope.name
    if isinstance(name, str):
        name = name.strip() or None

    label_selector = params.get("label_selector")
    field_selector = params.get("field_selector")
    groupby = params.get("groupby")
    extras = params.get("extras") if isinstance(params.get("extras"), dict) else {}

    needs_resolve = bool(name) and namespace in (None, "*") and _is_namespaced_kind(kind, capability_model)
    if needs_resolve and normalized_template in {
        "EXISTS_RESOURCE",
        "DESCRIBE_RESOURCE",
        "POD_DIAGNOSE",
        "DIAGNOSE_WORKLOAD",
        "SERVICE_DIAGNOSE_LB_PENDING",
        "DEPLOYMENT_ROLLOUT_STATUS",
    }:
        steps.append(
            _mk_step(
                StepType.RESOLVE,
                inputs={"kind": kind, "name": name, "namespace": None},
                expected_outputs=["resource.resolve"],
                stop_conditions=["STOP_IF_AMBIGUOUS_OR_NOT_FOUND"],
            )
        )

    if normalized_template == "EXISTS_RESOURCE":
        if name:
            steps.append(
                _mk_step(
                    StepType.GET,
                    inputs={"kind": kind, "namespace": namespace, "name": name},
                    expected_outputs=["resource.exists"],
                    stop_conditions=["STOP_ON_FOUND_OR_NOT_FOUND"],
                )
            )
        else:
            steps.append(
                _mk_step(
                    StepType.LIST,
                    inputs={
                        "kind": kind,
                        "namespace": namespace,
                        "limit": 1,
                        "label_selector": label_selector,
                        "field_selector": field_selector,
                    },
                    expected_outputs=["resource.count"],
                    stop_conditions=["STOP_AFTER_FIRST_PAGE"],
                )
            )

    elif normalized_template == "COUNT_RESOURCE":
        steps.append(
            _mk_step(
                StepType.LIST,
                inputs={
                    "kind": kind,
                    "namespace": namespace,
                    "limit": int(params.get("limit", 500)),
                    "label_selector": label_selector,
                    "field_selector": field_selector,
                    "groupby": groupby,
                    "extras": extras,
                },
                expected_outputs=["resource.count", "resource.list"],
                stop_conditions=["STOP_AFTER_COUNT"],
            )
        )
        if (kind or "").lower() == "pod" and bool(extras.get("bad_pods")):
            steps.append(
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={
                        "operation": "FILTER_BAD_PODS",
                        "kind": "Pod",
                        "namespace": namespace,
                        "limit": int(params.get("limit", 500)),
                        "label_selector": label_selector,
                        "field_selector": field_selector,
                        "extras": extras,
                    },
                    expected_outputs=["resource.aggregate", "resource.bad_pods"],
                    stop_conditions=[],
                )
            )
        if (kind or "").lower() == "pod" and str(groupby or "").lower() == "namespace":
            steps.append(
                _mk_step(
                    StepType.LIST,
                    inputs={
                        "kind": "Namespace",
                        "namespace": "*",
                        "limit": int(params.get("limit", 500)),
                    },
                    expected_outputs=["resource.list"],
                    stop_conditions=[],
                )
            )

    elif normalized_template == "LIST_RESOURCE":
        steps.append(
            _mk_step(
                StepType.LIST,
                inputs={
                    "kind": kind,
                    "namespace": namespace,
                    "limit": int(params.get("limit", 200)),
                    "label_selector": label_selector,
                    "field_selector": field_selector,
                    "groupby": groupby,
                    "extras": extras,
                },
                expected_outputs=["resource.list"],
                stop_conditions=["STOP_AFTER_LIST"],
            )
        )
        if (kind or "").lower() == "pod" and bool(extras.get("bad_pods")):
            steps.append(
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={
                        "operation": "FILTER_BAD_PODS",
                        "kind": "Pod",
                        "namespace": namespace,
                        "limit": int(params.get("limit", 500)),
                        "label_selector": label_selector,
                        "field_selector": field_selector,
                        "extras": extras,
                    },
                    expected_outputs=["resource.aggregate", "resource.bad_pods"],
                    stop_conditions=[],
                )
            )
        if extras.get("include_count"):
            steps.append(
                _mk_step(
                    StepType.AGGREGATE,
                    inputs={"kind": kind, "namespace": namespace, "groupby": groupby or "none"},
                    expected_outputs=["resource.aggregate"],
                    stop_conditions=[],
                )
            )

    elif normalized_template == "DESCRIBE_RESOURCE":
        if name:
            steps.extend(
                [
                    _mk_step(
                        StepType.GET,
                        inputs={"kind": kind, "namespace": namespace, "name": name},
                        expected_outputs=["resource.object"],
                        stop_conditions=["STOP_ON_NOT_FOUND"],
                    ),
                    _mk_step(
                        StepType.RELATED,
                        inputs={"kind": kind, "namespace": namespace, "name": name},
                        expected_outputs=["resource.related"],
                        stop_conditions=[],
                    ),
                ]
            )
        else:
            steps.append(
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": kind, "namespace": namespace, "limit": 100, "groupby": groupby},
                    expected_outputs=["resource.list", "resource.summary"],
                    stop_conditions=["STOP_AFTER_SUMMARY"],
                )
            )

    elif normalized_template == "POD_DIAGNOSE":
        if name:
            steps.extend(
                [
                    _mk_step(
                        StepType.GET,
                        inputs={"kind": "Pod", "namespace": namespace, "name": name},
                        expected_outputs=["resource.object", "resource.status"],
                        stop_conditions=["STOP_ON_NOT_FOUND"],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": "Pod", "namespace": namespace, "name": name, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.LOGS,
                        inputs={"kind": "Pod", "namespace": namespace, "name": name, "lines": 120},
                        expected_outputs=["logs.tail"],
                        stop_conditions=["STOP_IF_LOG_ACCESS_DENIED"],
                    ),
                    _mk_step(
                        StepType.OWNER_CHAIN,
                        inputs={"kind": "Pod", "namespace": namespace, "name": name, "max_depth": 4},
                        expected_outputs=["owner.chain"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.RELATED,
                        inputs={"kind": "Pod", "namespace": namespace, "name": name},
                        expected_outputs=["resource.related"],
                        stop_conditions=[],
                    ),
                ]
            )
        else:
            steps.extend(
                [
                    _mk_step(
                        StepType.LIST,
                        inputs={"kind": "Pod", "namespace": namespace, "limit": 100},
                        expected_outputs=["resource.list", "resource.status_summary"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": "Pod", "namespace": namespace, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                ]
            )

    elif normalized_template == "DIAGNOSE_WORKLOAD":
        if name:
            steps.extend(
                [
                    _mk_step(
                        StepType.GET,
                        inputs={"kind": kind, "namespace": namespace, "name": name},
                        expected_outputs=["resource.object", "resource.status"],
                        stop_conditions=["STOP_ON_NOT_FOUND"],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": kind, "namespace": namespace, "name": name, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.OWNER_CHAIN,
                        inputs={"kind": kind, "namespace": namespace, "name": name, "max_depth": 4},
                        expected_outputs=["owner.chain"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.RELATED,
                        inputs={"kind": kind, "namespace": namespace, "name": name},
                        expected_outputs=["resource.related"],
                        stop_conditions=[],
                    ),
                ]
            )
        else:
            steps.extend(
                [
                    _mk_step(
                        StepType.LIST,
                        inputs={"kind": kind, "namespace": namespace, "limit": 100},
                        expected_outputs=["resource.list", "resource.status_summary"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": kind, "namespace": namespace, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                ]
            )

    elif normalized_template == "SERVICE_DIAGNOSE_LB_PENDING":
        if name:
            steps.extend(
                [
                    _mk_step(
                        StepType.GET,
                        inputs={"kind": "Service", "namespace": namespace, "name": name},
                        expected_outputs=["resource.object", "resource.status"],
                        stop_conditions=["STOP_ON_NOT_FOUND"],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": "Service", "namespace": namespace, "name": name, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.RELATED,
                        inputs={"kind": "Service", "namespace": namespace, "name": name},
                        expected_outputs=["resource.related"],
                        stop_conditions=[],
                    ),
                ]
            )
        else:
            steps.extend(
                [
                    _mk_step(
                        StepType.LIST,
                        inputs={"kind": "Service", "namespace": namespace, "limit": 100},
                        expected_outputs=["resource.list", "resource.summary"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": "Service", "namespace": namespace, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                ]
            )

    elif normalized_template == "DEPLOYMENT_ROLLOUT_STATUS":
        if name:
            steps.extend(
                [
                    _mk_step(
                        StepType.GET,
                        inputs={"kind": "Deployment", "namespace": namespace, "name": name},
                        expected_outputs=["resource.object", "resource.status"],
                        stop_conditions=["STOP_ON_NOT_FOUND"],
                    ),
                    _mk_step(
                        StepType.EVENTS,
                        inputs={"kind": "Deployment", "namespace": namespace, "name": name, "limit": 30},
                        expected_outputs=["events.recent"],
                        stop_conditions=[],
                    ),
                    _mk_step(
                        StepType.OWNER_CHAIN,
                        inputs={"kind": "Deployment", "namespace": namespace, "name": name, "max_depth": 4},
                        expected_outputs=["owner.chain"],
                        stop_conditions=[],
                    ),
                ]
            )
        else:
            steps.append(
                _mk_step(
                    StepType.LIST,
                    inputs={"kind": "Deployment", "namespace": namespace, "limit": 100},
                    expected_outputs=["resource.list", "resource.summary"],
                    stop_conditions=["STOP_AFTER_SUMMARY"],
                )
            )

    elif normalized_template == "EVENT_SUMMARY":
        steps.append(
            _mk_step(
                StepType.EVENTS,
                inputs={"kind": kind, "namespace": namespace, "name": name, "limit": 40},
                expected_outputs=["events.recent", "resource.summary"],
                stop_conditions=["STOP_AFTER_SUMMARY"],
            )
        )

    elif normalized_template == "DIFF_RESOURCE":
        left_name = (params.get("extras") or {}).get("left_name") if isinstance(params.get("extras"), dict) else None
        right_name = (params.get("extras") or {}).get("right_name") if isinstance(params.get("extras"), dict) else None
        if not left_name:
            left_name = name
        steps.append(
            _mk_step(
                StepType.DIFF,
                inputs={"kind": kind, "namespace": namespace, "left_name": left_name, "right_name": right_name},
                expected_outputs=["resource.diff"],
                stop_conditions=["STOP_AFTER_DIFF"],
            )
        )

    # Enforce whitelist explicitly.
    for step in steps:
        if step.step_type.value not in STEP_TYPE_WHITELIST:
            raise ValueError(f"step type {step.step_type.value} is not allowed")
        if template_spec and template_spec.required_primitives and step.step_type.value not in set(template_spec.required_primitives):
            raise ValueError(
                f"step type {step.step_type.value} is not declared in required_primitives for template {normalized_template}"
            )

    return Plan(
        plan_id=str(uuid.uuid4()),
        objective=objective,
        template_id=normalized_template,
        steps=steps,
        planner_mode=selection_mode,
        reasons=reasons,
    )


def _template_for_objective(objective: Objective) -> str:
    if objective.operation == ObjectiveOperation.EXISTS:
        return "EXISTS_RESOURCE"
    if objective.operation == ObjectiveOperation.COUNT:
        return "COUNT_RESOURCE"
    if objective.operation == ObjectiveOperation.LIST:
        return "LIST_RESOURCE"
    if objective.operation == ObjectiveOperation.DESCRIBE:
        return "DESCRIBE_RESOURCE"
    if objective.operation == ObjectiveOperation.DIFF:
        return "DIFF_RESOURCE"
    if objective.operation == ObjectiveOperation.CAPABILITIES:
        return "CAPABILITIES_REPORT"
    if objective.operation == ObjectiveOperation.SEMANTIC_SEARCH:
        return "SEMANTIC_SEARCH"
    if objective.operation == ObjectiveOperation.DIAGNOSE:
        kind = objective.target_kinds[0] if objective.target_kinds else "Pod"
        return "POD_DIAGNOSE" if kind.lower() == "pod" else "DIAGNOSE_WORKLOAD"
    if objective.operation == ObjectiveOperation.HOWTO:
        return "HOWTO_GENERIC"
    return "DESCRIBE_RESOURCE"


def _params_from_objective(objective: Objective) -> Dict[str, Any]:
    template_id = _template_for_objective(objective)
    if template_id in {"SEMANTIC_SEARCH", "SIMILAR_INCIDENTS"}:
        return {
            "query_text": objective.question,
            "time_window": objective.constraints.get("time_window"),
            "filters": {
                "kind_ref": objective.target_kinds[0] if objective.target_kinds else None,
                "namespace": objective.scope.namespace,
                "name": objective.scope.name,
            },
            "extras": {"fallback": True},
        }
    if objective.operation in {ObjectiveOperation.CAPABILITIES, ObjectiveOperation.HOWTO}:
        params = {
            "scope": "cluster",
            "extras": {"fallback": True},
        }
    else:
        kind_ref = objective.target_kinds[0] if objective.target_kinds else "Pod"
        params = {
            "kind_ref": kind_ref,
            "name": objective.scope.name,
            "namespace": objective.scope.namespace,
            "scope": "*" if objective.scope.cluster_wide else "namespaced",
            "groupby": objective.constraints.get("groupby"),
            "label_selector": objective.constraints.get("label_selector"),
            "field_selector": objective.constraints.get("field_selector"),
            "extras": {"fallback": True},
        }

    spec = get_template(template_id)
    if not spec:
        return params
    allowed = set(((spec.param_schema or {}).get("properties") or {}).keys())
    return {k: v for k, v in params.items() if k in allowed}


def deterministic_planner(
    objective: Objective,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot] = None,
) -> Plan:
    template_id = _template_for_objective(objective)
    params = _params_from_objective(objective)
    return compile_template(
        template_id=template_id,
        params=params,
        capability_model=capability_model,
        objective=objective,
        selection_mode="fallback",
    )


def planner(
    objective: Objective,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot] = None,
) -> Plan:
    # Backward compatibility for legacy call sites.
    return deterministic_planner(objective, capability_model, catalog=catalog)


def _synthetic_capability_model(catalog: Optional[CatalogSnapshot]) -> ClusterCapabilityModel:
    resources: List[ApiResourceCapability] = []
    if catalog:
        for kind in catalog.counts_by_kind.keys():
            canonical = kind[:1].upper() + kind[1:]
            resources.append(
                ApiResourceCapability(
                    group="",
                    version="v1",
                    kind=canonical,
                    plural=f"{kind}s" if not kind.endswith("s") else kind,
                    namespaced=kind not in {"node", "namespace", "storageclass", "ingressclass"},
                    verbs=["get", "list"],
                )
            )
    return ClusterCapabilityModel(
        cluster_context=catalog.cluster_context if catalog else "unknown",
        discovered_at=0,
        api_resources=resources,
        crds=[],
        kind_aliases=ClusterCapabilityModel._build_aliases(resources, []),
        kind_to_resource={r.kind.lower(): r for r in resources},
        kind_to_crd={},
    )


def make_plan(
    user_question: str,
    catalog: Optional[CatalogSnapshot] = None,
    parsed: Any = None,
    intent_result: Any = None,
) -> Plan:
    """
    Backward-compatible entrypoint. `parsed` and `intent_result` are ignored.
    """
    capability_model = _synthetic_capability_model(catalog)
    objective = extract_objective(user_question, capability_model, catalog)
    return deterministic_planner(objective, capability_model, catalog)

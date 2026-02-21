from __future__ import annotations

import json
import re
import time
import threading
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .capability_model import ClusterCapabilityModel
from .catalog import CatalogSnapshot
from .config import settings
from .input_classifier import InputClassification, InputType, classify_input
from .llm.health import check_llm_health
from .llm.providers import rewrite_provider, selector_provider
from .normalizer import normalize_query
from .schemas import CandidateRoute, NormalizedQuery
from .objective import ObjectiveOperation, extract_objective
from .templates import get_template, template_ids, templates_summary, validate_template_params
from .trace import TraceRecorder


_NAMESPACE_STOPWORDS = {
    "we",
    "i",
    "you",
    "they",
    "he",
    "she",
    "it",
    "our",
    "my",
    "your",
    "their",
}

_INVENTORY_INTENTS = {
    "INVENTORY_COUNT",
    "INVENTORY_LIST",
}

_ALLOWED_PARAM_KEYS = {
    "kind_ref",
    "name",
    "namespace",
    "scope",
    "label_selector",
    "field_selector",
    "time_window",
    "groupby",
    "limit",
    "top_k",
    "query_text",
    "incident_text",
    "filters",
    "last_n",
    "annotation_key",
    "annotation_value",
    "raw_text",
    "raw_input",
    "extras",
}

_SELECTOR_CIRCUIT: Dict[str, Dict[str, Any]] = {}
_SELECTOR_CIRCUIT_LOCK = threading.Lock()


class RoutingInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = "llm"
    reason: str = "selected by llm"


class SelectionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str
    confidence: float = 0.0
    params: Dict[str, Any] = Field(default_factory=dict)
    assumptions: List[str] = Field(default_factory=list)
    missing_inputs: List[str] = Field(default_factory=list)
    input_type: Optional[str] = None
    derived_intent: Optional[str] = None
    routing: RoutingInfo = Field(default_factory=RoutingInfo)


class SelectionTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str
    template_id: str
    confidence: float
    params: Dict[str, Any] = Field(default_factory=dict)
    assumptions: List[str] = Field(default_factory=list)
    missing_inputs: List[str] = Field(default_factory=list)
    input_type: Optional[str] = None
    derived_intent: Optional[str] = None
    llm_error: Optional[str] = None
    latency_ms: int = 0
    reason: str = ""


def _selection_schema() -> Dict[str, Any]:
    template_enum = template_ids()
    input_types = [token.value for token in InputType]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["template_id", "confidence", "params", "assumptions", "missing_inputs", "routing"],
        "properties": {
            "template_id": {"type": "string", "enum": template_enum},
            "confidence": {"type": "number"},
            "input_type": {"type": ["string", "null"], "enum": input_types + [None]},
            "derived_intent": {"type": ["string", "null"]},
            "params": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "kind_ref": {"type": ["string", "null"]},
                    "name": {"type": ["string", "null"]},
                    "namespace": {"type": ["string", "null"]},
                    "scope": {"type": ["string", "null"], "enum": ["*", "cluster", "namespaced", None]},
                    "label_selector": {"type": ["string", "null"]},
                    "field_selector": {"type": ["string", "null"]},
                    "time_window": {"type": ["string", "null"]},
                    "groupby": {"type": ["string", "null"], "enum": ["namespace", "phase", "label", None]},
                    "limit": {"type": ["integer", "null"]},
                    "top_k": {"type": ["integer", "null"]},
                    "query_text": {"type": ["string", "null"]},
                    "incident_text": {"type": ["string", "null"]},
                    "last_n": {"type": ["integer", "null"]},
                    "annotation_key": {"type": ["string", "null"]},
                    "annotation_value": {"type": ["string", "null"]},
                    "raw_text": {"type": ["string", "null"]},
                    "raw_input": {"type": ["string", "null"]},
                    "filters": {
                        "type": ["object", "null"],
                        "additionalProperties": False,
                        "properties": {
                            "kind_ref": {"type": ["string", "null"]},
                            "namespace": {"type": ["string", "null"]},
                            "name": {"type": ["string", "null"]},
                            "tags": {"type": ["array", "null"], "items": {"type": "string"}},
                            "bad_pods": {"type": ["boolean", "null"]},
                            "bad_pod_definition": {"type": ["object", "null"]},
                        },
                    },
                    "extras": {"type": ["object", "null"]},
                },
            },
            "assumptions": {"type": "array", "items": {"type": "string"}},
            "missing_inputs": {"type": "array", "items": {"type": "string"}},
            "routing": {
                "type": "object",
                "additionalProperties": False,
                "required": ["mode", "reason"],
                "properties": {
                    "mode": {"type": "string", "enum": ["llm", "fallback"]},
                    "reason": {"type": "string"},
                },
            },
        },
    }


def _capability_summary(capability_model: ClusterCapabilityModel) -> Dict[str, Any]:
    rows = capability_model.list_api_resources()
    kinds = sorted({str(row.get("kind")) for row in rows if row.get("kind")})
    return {
        "cluster_context": capability_model.cluster_context,
        "supported_kinds_sample": kinds[:40],
        "kind_aliases": {k: v for k, v in list(capability_model.kind_aliases.items())[:50]},
    }


def _sanitize_params(params: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in (params or {}).items():
        if key not in _ALLOWED_PARAM_KEYS:
            continue
        if key == "extras":
            if not isinstance(value, dict):
                continue
            extras = {}
            for ek, ev in value.items():
                if any(token in ek.lower() for token in ["password", "token", "secret", "key"]):
                    extras[ek] = "<redacted>"
                else:
                    extras[ek] = ev
            out[key] = extras
            continue
        if key == "filters":
            if not isinstance(value, dict):
                continue
            allowed_filter_keys = {"kind_ref", "namespace", "name", "tags", "bad_pods", "bad_pod_definition"}
            filters = {}
            for fk, fv in value.items():
                if fk not in allowed_filter_keys:
                    continue
                if isinstance(fv, str):
                    filters[fk] = fv.strip() or None
                elif fk == "tags" and isinstance(fv, list):
                    filters[fk] = [str(x).strip() for x in fv if str(x).strip()][:10]
                else:
                    filters[fk] = fv
            out[key] = filters
            continue
        if isinstance(value, str):
            val = value.strip()
            out[key] = val if val else None
        else:
            out[key] = value

    ns = out.get("namespace")
    if isinstance(ns, str) and ns.lower() in _NAMESPACE_STOPWORDS:
        out["namespace"] = None
    if isinstance(out.get("filters"), dict):
        fns = out["filters"].get("namespace")
        if isinstance(fns, str) and fns.lower() in _NAMESPACE_STOPWORDS:
            out["filters"]["namespace"] = None
    return out


def _normalize_selection_raw(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict) and isinstance(raw.get("selection"), dict):
        raw = raw.get("selection")
    if not isinstance(raw, dict):
        return {}

    out = dict(raw)
    if not out.get("template_id") and out.get("id"):
        out["template_id"] = out.get("id")
    if "id" in out:
        out.pop("id", None)

    if not isinstance(out.get("params"), dict):
        params: Dict[str, Any] = {}
        # Common provider shapes.
        for alt in ("param_hints", "parameters", "args"):
            candidate = out.get(alt)
            if isinstance(candidate, dict):
                params.update(candidate)
                out.pop(alt, None)
        # Flattened key/value outputs.
        for key in list(_ALLOWED_PARAM_KEYS):
            if key in out:
                params[key] = out.pop(key)
        out["params"] = params

    if "confidence" not in out:
        score = out.get("score")
        if isinstance(score, (int, float)):
            out["confidence"] = float(score)
        else:
            out["confidence"] = 0.75
    if "assumptions" not in out or not isinstance(out.get("assumptions"), list):
        out["assumptions"] = []
    if "missing_inputs" not in out or not isinstance(out.get("missing_inputs"), list):
        out["missing_inputs"] = []
    if "routing" not in out or not isinstance(out.get("routing"), dict):
        out["routing"] = {"mode": "llm", "reason": "normalized llm output"}
    else:
        routing = dict(out["routing"])
        if routing.get("mode") not in {"llm", "fallback"}:
            routing["mode"] = "llm"
        if not routing.get("reason"):
            routing["reason"] = "normalized llm output"
        out["routing"] = routing
    if "input_type" not in out:
        out["input_type"] = None
    if "derived_intent" not in out:
        out["derived_intent"] = None

    allowed_top = {
        "template_id",
        "confidence",
        "params",
        "assumptions",
        "missing_inputs",
        "input_type",
        "derived_intent",
        "routing",
    }
    return {k: v for k, v in out.items() if k in allowed_top}


def _repair_missing_required_params(
    payload: Dict[str, Any],
    *,
    question: str,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot],
) -> Dict[str, Any]:
    out = dict(payload or {})
    params = dict(out.get("params") or {})
    template_id = str(out.get("template_id") or "")

    if not template_id:
        objective_guess = extract_objective(question, capability_model, catalog)
        kind_guess = objective_guess.target_kinds[0] if objective_guess.target_kinds else "Pod"
        template_id = _template_for_operation(objective_guess.operation, kind_guess)
        out["template_id"] = template_id

    spec = get_template(template_id)
    required = set(((spec.param_schema or {}).get("required") or []) if spec else [])
    allowed = set(((spec.param_schema or {}).get("properties") or {}).keys() if spec else [])
    if "kind_ref" in required and not params.get("kind_ref"):
        # Deterministic inference for required kind.
        objective_guess = extract_objective(question, capability_model, catalog)
        if objective_guess.target_kinds:
            params["kind_ref"] = objective_guess.target_kinds[0]
        else:
            params["kind_ref"] = "Pod"
    if params and "scope" in allowed and not params.get("scope"):
        params["scope"] = "*"
    if "query_text" in required and not params.get("query_text"):
        params["query_text"] = question
    if "incident_text" in required and not params.get("incident_text"):
        params["incident_text"] = question
    if "raw_input" in required and not params.get("raw_input"):
        params["raw_input"] = question
    if "raw_text" in required and not params.get("raw_text"):
        params["raw_text"] = question
    if "time_window" in required and not params.get("time_window"):
        params["time_window"] = "7d"

    out["params"] = params
    return out


def _template_for_operation(operation: ObjectiveOperation, kind_ref: str) -> str:
    if operation == ObjectiveOperation.EXISTS:
        return "EXISTS_RESOURCE"
    if operation == ObjectiveOperation.COUNT:
        return "COUNT_RESOURCE"
    if operation == ObjectiveOperation.LIST:
        return "LIST_RESOURCE"
    if operation == ObjectiveOperation.DESCRIBE:
        return "DESCRIBE_RESOURCE"
    if operation == ObjectiveOperation.DIAGNOSE:
        return "POD_DIAGNOSE" if (kind_ref or "").lower() == "pod" else "DIAGNOSE_WORKLOAD"
    if operation == ObjectiveOperation.DIFF:
        return "DIFF_RESOURCE"
    if operation == ObjectiveOperation.HOWTO:
        return "HOWTO_GENERIC"
    if operation == ObjectiveOperation.CAPABILITIES:
        return "CAPABILITIES_REPORT"
    if operation == ObjectiveOperation.SEMANTIC_SEARCH:
        return "SEMANTIC_SEARCH"
    return "DESCRIBE_RESOURCE"


def _selector_circuit_status(provider_key: str) -> Dict[str, Any]:
    now = time.time()
    with _SELECTOR_CIRCUIT_LOCK:
        state = dict(_SELECTOR_CIRCUIT.get(provider_key) or {})
    fails = int(state.get("fails", 0))
    open_until = float(state.get("open_until", 0.0))
    is_open = open_until > now
    if not is_open and open_until > 0:
        with _SELECTOR_CIRCUIT_LOCK:
            _SELECTOR_CIRCUIT.pop(provider_key, None)
        return {"open": False, "fails": 0, "open_until": 0.0}
    return {"open": is_open, "fails": fails, "open_until": open_until}


def _selector_circuit_record_failure(provider_key: str, error: Optional[str]) -> Dict[str, Any]:
    now = time.time()
    threshold = int(settings.llm_selector_circuit_failures)
    cooldown = float(settings.llm_selector_circuit_cooldown_seconds)
    with _SELECTOR_CIRCUIT_LOCK:
        state = dict(_SELECTOR_CIRCUIT.get(provider_key) or {})
        text = str(error or "").lower()
        increment = 2 if any(tok in text for tok in ["timeout", "timed out", "latency", "deadline"]) else 1
        fails = int(state.get("fails", 0)) + increment
        open_until = float(state.get("open_until", 0.0))
        if fails >= threshold:
            open_until = now + cooldown
        _SELECTOR_CIRCUIT[provider_key] = {
            "fails": fails,
            "open_until": open_until,
            "last_error": error or "",
            "timeout_reason": error if increment > 1 else "",
            "last_ts": now,
        }
        return dict(_SELECTOR_CIRCUIT[provider_key])


def _selector_circuit_record_success(provider_key: str) -> None:
    with _SELECTOR_CIRCUIT_LOCK:
        _SELECTOR_CIRCUIT.pop(provider_key, None)


def _provider_cache_key(provider: Any) -> str:
    key = getattr(provider, "cache_key", None)
    if isinstance(key, str) and key.strip():
        return key
    name = str(getattr(provider, "name", "provider"))
    endpoint = str(getattr(provider, "endpoint", ""))
    model = str(getattr(provider, "model", ""))
    return f"{name}|{endpoint}|{model}"


def _is_yes_no_question(normalized_q: str) -> bool:
    return bool(
        re.search(r"^(do|does|did|is|are|was|were|can|could|should|would)\b", normalized_q)
        or "do we have" in normalized_q
        or "is there" in normalized_q
        or "are there" in normalized_q
    )


def _asks_list_or_count(normalized_q: str) -> bool:
    return bool(re.search(r"\b(list|show|which|what are|how many|count|number of)\b", normalized_q))


def _is_stopword_namespace(ns: Any) -> bool:
    return isinstance(ns, str) and ns.strip().lower() in _NAMESPACE_STOPWORDS


def _detect_derived_template(normalized_q: str) -> tuple[Optional[str], Dict[str, Any], Optional[str]]:
    if (
        re.search(r"\b(namespace|namespaces)\b.*\b(without|no|does not have)\b.*\bpod", normalized_q)
        or re.search(r"\bnamespace\b.*\bwithout pods\b", normalized_q)
    ):
        return "NAMESPACES_WITHOUT_PODS", {"scope": "*"}, "namespaces_without_pods"
    if re.search(r"\b(service|services)\b.*\b(without|no)\b.*\b(endpoint|endpoints|endpointslice)", normalized_q):
        return "SERVICES_WITHOUT_ENDPOINTS", {"scope": "*"}, "services_without_endpoints"
    if re.search(r"\bpod(s)?\b.*\bannotation\b", normalized_q):
        key = None
        value = None
        key_match = re.search(r"\bannotation\s+(?:key\s+)?([A-Za-z0-9./_-]+)", normalized_q)
        kv_match = re.search(r"\bannotation\s+([A-Za-z0-9./_-]+)\s*=\s*([A-Za-z0-9._/-]+)", normalized_q)
        if kv_match:
            key = kv_match.group(1)
            value = kv_match.group(2)
        elif key_match:
            key = key_match.group(1)
        if key:
            return (
                "PODS_WITH_ANNOTATION",
                {"annotation_key": key, "annotation_value": value, "scope": "*"},
                "pods_with_annotation",
            )
    return None, {}, None


def _is_time_or_history_query(normalized_q: str) -> bool:
    return bool(
        re.search(
            r"\b(yesterday|last\s+\d+\s*(m|min|minute|h|hour|d|day|w|week)s?|last week|earlier|previously|used to|regression|since)\b",
            normalized_q,
        )
    )


def _looks_log_or_diag_question(normalized_q: str) -> bool:
    return bool(
        re.search(r"\b(why|what is this|not working|error|failed|failure|crash|backoff|scheduling|forbidden)\b", normalized_q)
    )


def _normalized_inventory_selection(
    nq: Optional[NormalizedQuery],
    cls: InputClassification,
    *,
    mode: str,
    reason: str,
    confidence: Optional[float] = None,
) -> Optional[SelectionPayload]:
    if nq is None or nq.intent not in _INVENTORY_INTENTS:
        return None
    top = nq.candidate_routes[0] if nq.candidate_routes else None
    if top is None:
        return None
    template_id = str(top.template_id)
    params: Dict[str, Any] = dict(top.params or {})
    extras = params.get("extras")
    if not isinstance(extras, dict):
        extras = {}
        params["extras"] = extras
    extras.setdefault("normalized_route", True)
    extras.setdefault("normalized_intent", nq.intent)
    if nq.primary_kind:
        extras.setdefault("primary_kind", nq.primary_kind)

    spec = get_template(template_id)
    if spec:
        allowed = set(((spec.param_schema or {}).get("properties") or {}).keys())
        params = {k: v for k, v in params.items() if k in allowed}

    return SelectionPayload(
        template_id=template_id,
        confidence=float(confidence if confidence is not None else nq.confidence),
        params=params,
        assumptions=["deterministic normalized routing"],
        missing_inputs=[],
        input_type=cls.input_type.value,
        derived_intent=None,
        routing=RoutingInfo(mode=mode, reason=reason),
    )


def _normalized_has_bad_pods(nq: Optional[NormalizedQuery]) -> bool:
    if nq is None:
        return False
    extras = nq.params.get("extras") if isinstance(nq.params, dict) else None
    if isinstance(extras, dict) and bool(extras.get("bad_pods")):
        return True
    for route in nq.candidate_routes:
        rx = route.params.get("extras") if isinstance(route.params, dict) else None
        if isinstance(rx, dict) and bool(rx.get("bad_pods")):
            return True
    return False


def _selection_from_candidate_route(
    route: CandidateRoute,
    *,
    cls: InputClassification,
    mode: str,
    reason: str,
) -> SelectionPayload:
    params: Dict[str, Any] = dict(route.params or {})
    extras = params.get("extras")
    if not isinstance(extras, dict):
        extras = {}
        params["extras"] = extras
    extras.setdefault("normalized_route", True)
    spec = get_template(route.template_id)
    if spec:
        allowed = set(((spec.param_schema or {}).get("properties") or {}).keys())
        params = {k: v for k, v in params.items() if k in allowed}
    return SelectionPayload(
        template_id=str(route.template_id),
        confidence=float(route.score),
        params=params,
        assumptions=list(route.reasons or []),
        missing_inputs=[],
        input_type=cls.input_type.value,
        derived_intent=None,
        routing=RoutingInfo(mode=mode, reason=reason),
    )


def post_selection_validate_and_repair(
    question: str,
    selection: SelectionPayload,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot],
    cls: InputClassification,
    normalized_query: Optional[NormalizedQuery] = None,
) -> SelectionPayload:
    normalized_q = " ".join(str(question or "").strip().lower().split())
    nq = normalized_query
    candidate = selection.model_dump()
    template_id = str(candidate.get("template_id") or "DESCRIBE_RESOURCE").strip().upper()
    params = _sanitize_params(candidate.get("params") or {})
    derived_intent = candidate.get("derived_intent")

    # Derived/relational guardrails always win over generic templates.
    derived_template, derived_params, derived_hint = _detect_derived_template(normalized_q)
    if derived_template:
        template_id = derived_template
        params = dict(derived_params)
        derived_intent = derived_hint

    # Normalized bad-pod intent should stay inventory/summary and not drift to diagnose templates.
    if _normalized_has_bad_pods(nq):
        if template_id in {"POD_DIAGNOSE", "DIAGNOSE_WORKLOAD", "DESCRIBE_RESOURCE"}:
            inv = _normalized_inventory_selection(
                nq,
                cls,
                mode="llm",
                reason="normalized bad-pod guardrail",
                confidence=float(candidate.get("confidence") or 0.6),
            )
            if inv is not None:
                candidate = inv.model_dump()
                candidate = _repair_missing_required_params(
                    candidate,
                    question=question,
                    capability_model=capability_model,
                    catalog=catalog,
                )
                repaired = SelectionPayload.model_validate(candidate)
                _validate_selection(repaired)
                return repaired
        extras = params.get("extras")
        if not isinstance(extras, dict):
            extras = {}
            params["extras"] = extras
        extras["bad_pods"] = True
        bad_def = None
        if nq is not None and isinstance(nq.params, dict):
            nx = nq.params.get("extras")
            if isinstance(nx, dict):
                candidate_def = nx.get("bad_pod_definition")
                if isinstance(candidate_def, dict):
                    bad_def = candidate_def
        if isinstance(bad_def, dict):
            extras["bad_pod_definition"] = bad_def
        params["kind_ref"] = "Pod"
        if not params.get("scope"):
            params["scope"] = "*"

    # Logs / kubectl / yaml payloads should prefer log-aware templates.
    if cls.input_type in {InputType.LOGS, InputType.KUBECTL_OUTPUT, InputType.YAML, InputType.MIXED} and _looks_log_or_diag_question(normalized_q):
        if template_id in {
            "EXISTS_RESOURCE",
            "COUNT_RESOURCE",
            "LIST_RESOURCE",
            "DESCRIBE_RESOURCE",
            "POD_DIAGNOSE",
            "DIAGNOSE_WORKLOAD",
        }:
            if cls.likely_name:
                template_id = "LOG_VALIDATE_POD"
            else:
                template_id = "LOG_EXPLAIN"
            params = {
                "raw_text": question,
                "kind_ref": cls.likely_kind or params.get("kind_ref") or "Pod",
                "name": cls.likely_name,
                "namespace": cls.likely_namespace,
                "time_window": params.get("time_window") or "7d",
            }

    # Yes/no should map to existence checks unless user explicitly asked list/count.
    if _is_yes_no_question(normalized_q) and not _asks_list_or_count(normalized_q):
        if template_id in {"COUNT_RESOURCE", "LIST_RESOURCE", "DESCRIBE_RESOURCE"}:
            template_id = "EXISTS_RESOURCE"

    if _is_time_or_history_query(normalized_q) and template_id not in {
        "SEMANTIC_SEARCH",
        "SIMILAR_INCIDENTS",
        "WHAT_CHANGED_RESOURCE",
        "LOG_EXPLAIN",
        "LOG_VALIDATE_POD",
    }:
        if params.get("name") or cls.likely_name:
            template_id = "WHAT_CHANGED_RESOURCE"
            params = {
                "kind_ref": params.get("kind_ref") or cls.likely_kind or "Pod",
                "name": params.get("name") or cls.likely_name,
                "namespace": params.get("namespace") or cls.likely_namespace,
                "time_window": params.get("time_window") or "7d",
                "last_n": int(params.get("last_n") or 2),
            }
        else:
            template_id = "SEMANTIC_SEARCH"
            params = {
                "query_text": question,
                "time_window": params.get("time_window") or "7d",
                "top_k": int(params.get("top_k") or settings.memory_top_k),
                "filters": {
                    "kind_ref": params.get("kind_ref") or cls.likely_kind,
                    "namespace": params.get("namespace") or cls.likely_namespace,
                    "name": params.get("name") or cls.likely_name,
                },
            }

    # Semantic candidates should trigger automatically on log payloads.
    if cls.input_type in {InputType.LOGS, InputType.KUBECTL_OUTPUT, InputType.MIXED} and template_id in {"LOG_EXPLAIN", "LOG_VALIDATE_POD"}:
        extras = params.setdefault("extras", {}) if isinstance(params, dict) else {}
        if isinstance(extras, dict):
            extras.setdefault("semantic_candidate", "SIMILAR_INCIDENTS")

    # Enforce namespace sanity.
    namespace = params.get("namespace")
    if _is_stopword_namespace(namespace):
        params["namespace"] = "*"
    filters = params.get("filters")
    if isinstance(filters, dict) and _is_stopword_namespace(filters.get("namespace")):
        filters["namespace"] = "*"

    objective_guess = None

    def _objective_guess():
        nonlocal objective_guess
        if objective_guess is None:
            objective_guess = extract_objective(question, capability_model, catalog)
        return objective_guess

    # Ensure required kind where relevant.
    required_kind_templates = {
        "EXISTS_RESOURCE",
        "COUNT_RESOURCE",
        "LIST_RESOURCE",
        "DESCRIBE_RESOURCE",
        "DIAGNOSE_WORKLOAD",
        "SERVICE_DIAGNOSE_LB_PENDING",
        "DEPLOYMENT_ROLLOUT_STATUS",
        "DIFF_RESOURCE",
        "WHAT_CHANGED_RESOURCE",
        "LOG_VALIDATE_POD",
    }
    if template_id in required_kind_templates and not params.get("kind_ref"):
        guess = _objective_guess()
        if guess.target_kinds:
            params["kind_ref"] = guess.target_kinds[0]
        elif cls.likely_kind:
            params["kind_ref"] = cls.likely_kind
        else:
            params["kind_ref"] = "Pod"

    # Unsupported kind repair.
    kind_ref = params.get("kind_ref")
    if isinstance(kind_ref, str) and kind_ref.strip():
        canonical = capability_model.resolve_kind_aliases(kind_ref) or kind_ref
        if template_id not in {"CAPABILITIES_REPORT", "HOWTO_GENERIC", "RBAC_DENIED_HELP"} and not capability_model.is_kind_supported(canonical):
            template_id = "CAPABILITIES_REPORT"
            params = {"scope": "cluster", "extras": {"unsupported_kind": kind_ref, "repaired": True}}

    candidate = {
        "template_id": template_id,
        "confidence": float(candidate.get("confidence") or 0.5),
        "params": params,
        "assumptions": list(candidate.get("assumptions") or []),
        "missing_inputs": list(candidate.get("missing_inputs") or []),
        "input_type": cls.input_type.value,
        "derived_intent": derived_intent,
        "routing": candidate.get("routing") or {"mode": "llm", "reason": "post-selection repair"},
    }
    candidate = _repair_missing_required_params(
        candidate,
        question=question,
        capability_model=capability_model,
        catalog=catalog,
    )
    repaired = SelectionPayload.model_validate(candidate)
    _validate_selection(repaired)
    return repaired


def _fallback_select(
    question: str,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot],
    cls: Optional[InputClassification] = None,
    normalized_query: Optional[NormalizedQuery] = None,
) -> SelectionPayload:
    objective = extract_objective(question, capability_model, catalog)
    kind_ref = objective.target_kinds[0] if objective.target_kinds else "Pod"
    template_id = _template_for_operation(objective.operation, kind_ref)
    normalized_q = objective.normalized_question
    cls = cls or classify_input(question)
    normalized_query = normalized_query or normalize_query(question, cls)
    if normalized_query.deterministic_high_confidence and normalized_query.candidate_routes:
        return _selection_from_candidate_route(
            normalized_query.candidate_routes[0],
            cls=cls,
            mode="fallback",
            reason="deterministic normalized fallback",
        )

    derived_template, derived_params, derived_hint = _detect_derived_template(normalized_q)
    if derived_template:
        return SelectionPayload(
            template_id=derived_template,
            confidence=0.45,
            params=derived_params,
            assumptions=["deterministic fallback: derived relation query"],
            missing_inputs=[],
            input_type=cls.input_type.value,
            derived_intent=derived_hint,
            routing=RoutingInfo(mode="fallback", reason="deterministic derived fallback"),
        )

    normalized_pick = _normalized_inventory_selection(
        normalized_query,
        cls,
        mode="fallback",
        reason="deterministic normalized fallback",
    )
    if normalized_pick is not None and normalized_query.confidence >= 0.75:
        return normalized_pick

    if cls.input_type in {InputType.LOGS, InputType.KUBECTL_OUTPUT, InputType.YAML, InputType.MIXED} and _looks_log_or_diag_question(normalized_q):
        return SelectionPayload(
            template_id="LOG_VALIDATE_POD" if cls.likely_name else "LOG_EXPLAIN",
            confidence=0.45,
            params={
                "raw_text": question,
                "kind_ref": cls.likely_kind or kind_ref,
                "name": cls.likely_name,
                "namespace": cls.likely_namespace,
                "time_window": "7d",
                "extras": {"fallback": True, "intent_hint": "LOG_INPUT", "semantic_candidate": "SIMILAR_INCIDENTS"},
            },
            assumptions=["deterministic fallback: log/kubectl/yaml payload"],
            missing_inputs=[],
            input_type=cls.input_type.value,
            routing=RoutingInfo(mode="fallback", reason="deterministic log fallback"),
        )

    if any(t in normalized_q for t in ["search memory", "what do we know about", "search history", "history of", "show similar"]):
        return SelectionPayload(
            template_id="SEMANTIC_SEARCH",
            confidence=0.4,
            params={
                "query_text": question,
                "time_window": "7d",
                "filters": {"kind_ref": kind_ref if objective.target_kinds else None, "namespace": objective.scope.namespace},
                "top_k": settings.memory_top_k,
                "extras": {"fallback": True, "intent_hint": "SEMANTIC_SEARCH"},
            },
            assumptions=["deterministic fallback: semantic query"],
            missing_inputs=[],
            input_type=cls.input_type.value,
            routing=RoutingInfo(mode="fallback", reason="deterministic semantic fallback"),
        )
    if any(t in normalized_q for t in ["have we seen", "similar incident", "similar issue"]):
        return SelectionPayload(
            template_id="SIMILAR_INCIDENTS",
            confidence=0.4,
            params={
                "incident_text": question,
                "time_window": "7d",
                "top_k": settings.memory_top_k,
                "filters": {"kind_ref": kind_ref if objective.target_kinds else None, "namespace": objective.scope.namespace},
                "extras": {"fallback": True, "intent_hint": "SIMILAR_INCIDENTS"},
            },
            assumptions=["deterministic fallback: similar incidents"],
            missing_inputs=[],
            input_type=cls.input_type.value,
            routing=RoutingInfo(mode="fallback", reason="deterministic semantic fallback"),
        )
    if "what changed" in normalized_q and any(t in normalized_q for t in ["since", "yesterday", "last week", "last "]):
        if not objective.scope.name:
            return SelectionPayload(
                template_id="SEMANTIC_SEARCH",
                confidence=0.35,
                params={
                    "query_text": question,
                    "time_window": "7d",
                    "top_k": settings.memory_top_k,
                    "filters": {"kind_ref": kind_ref if objective.target_kinds else None},
                    "extras": {"fallback": True, "intent_hint": "WHAT_CHANGED_MISSING_NAME"},
                },
                assumptions=["deterministic fallback: missing resource name"],
                missing_inputs=["name"],
                input_type=cls.input_type.value,
                routing=RoutingInfo(mode="fallback", reason="what-changed missing name fallback"),
            )
        return SelectionPayload(
            template_id="WHAT_CHANGED_RESOURCE",
            confidence=0.4,
            params={
                "kind_ref": kind_ref,
                "name": objective.scope.name,
                "namespace": objective.scope.namespace,
                "time_window": "1d" if "yesterday" in normalized_q else "7d",
                "last_n": 2,
                "extras": {"fallback": True, "intent_hint": "WHAT_CHANGED_RESOURCE"},
            },
            assumptions=["deterministic fallback: what changed query"],
            missing_inputs=["name"] if not objective.scope.name else [],
            input_type=cls.input_type.value,
            routing=RoutingInfo(mode="fallback", reason="deterministic semantic fallback"),
        )

    normalized = normalized_q
    asks_names = bool(re.search(r"\b(name|names|list|what are)\b", normalized))
    if objective.operation == ObjectiveOperation.COUNT and asks_names:
        template_id = "LIST_RESOURCE"

    scope_val = "*" if objective.scope.cluster_wide else "namespaced"
    params: Dict[str, Any] = {"extras": {"fallback": True, "intent_hint": objective.operation.value}}
    if template_id not in {"CAPABILITIES_REPORT", "RBAC_DENIED_HELP", "HOWTO_GENERIC"}:
        params.update(
            {
                "kind_ref": kind_ref,
                "name": objective.scope.name,
                "namespace": objective.scope.namespace,
                "scope": scope_val,
            }
        )
    if template_id in {"EXISTS_RESOURCE", "COUNT_RESOURCE", "LIST_RESOURCE"}:
        params["label_selector"] = objective.constraints.get("label_selector")
        params["field_selector"] = objective.constraints.get("field_selector")
    if template_id in {"COUNT_RESOURCE", "LIST_RESOURCE"}:
        params["groupby"] = objective.constraints.get("groupby")
    if template_id in {"CAPABILITIES_REPORT", "RBAC_DENIED_HELP", "HOWTO_GENERIC"}:
        params = {"scope": "cluster", "extras": {"fallback": True, "intent_hint": template_id}}
    if template_id == "LIST_RESOURCE" and objective.operation == ObjectiveOperation.COUNT and asks_names:
        extras = params.setdefault("extras", {})
        extras["include_count"] = True

    spec = get_template(template_id)
    if spec:
        allowed = set(((spec.param_schema or {}).get("properties") or {}).keys())
        params = {k: v for k, v in params.items() if k in allowed}

    return SelectionPayload(
        template_id=template_id,
        confidence=0.35,
        params=params,
        assumptions=["deterministic fallback"],
        missing_inputs=[],
        input_type=cls.input_type.value,
        routing=RoutingInfo(mode="fallback", reason="fallback selector used"),
    )


def _build_selector_prompt(
    question: str,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot],
    cls: InputClassification,
    normalized_query: Optional[NormalizedQuery] = None,
) -> str:
    payload = {
        "instruction": [
            "Select exactly one template id.",
            "Fill only schema-valid params.",
            "Use safe defaults: scope='*' when namespace unknown.",
            "Use SEMANTIC_SEARCH for memory/history/similarity queries.",
            "Use WHAT_CHANGED_RESOURCE for 'what changed ... since ...' queries.",
            "For logs/kubectl/yaml payloads prefer LOG_EXPLAIN or LOG_VALIDATE_POD.",
            "For yes/no questions use EXISTS_RESOURCE unless user explicitly asks list/count.",
            "Never output kubectl commands or prose.",
            "Return JSON only.",
        ],
        "question": question,
        "normalized_query": (
            {
                "raw": normalized_query.raw,
                "input_type": normalized_query.input_type,
                "primary_kind": normalized_query.primary_kind,
                "intent": normalized_query.intent,
                "params": normalized_query.params,
                "derived_template_id": normalized_query.derived_template_id,
                "contradictions": [c.model_dump() for c in normalized_query.contradictions],
                "confidence": normalized_query.confidence,
                "deterministic_high_confidence": normalized_query.deterministic_high_confidence,
                "candidate_routes": [r.model_dump() for r in normalized_query.candidate_routes[:4]],
                "notes": normalized_query.notes,
            }
            if normalized_query is not None
            else None
        ),
        "input_classification": cls.model_dump(),
        "capabilities": _capability_summary(capability_model),
        "templates": templates_summary(limit_examples=1),
        "catalog_namespaces": list((catalog.namespaces if catalog else [])[:20]),
    }
    return json.dumps(payload, ensure_ascii=True)


def _validate_selection(selection: SelectionPayload) -> None:
    if selection.template_id not in set(template_ids()):
        raise ValueError(f"invalid template_id: {selection.template_id}")
    if not (0.0 <= float(selection.confidence) <= 1.0):
        raise ValueError("confidence must be between 0 and 1")
    _, errors = validate_template_params(selection.template_id, selection.params)
    if errors:
        raise ValueError(f"invalid params: {'; '.join(errors)}")


def select_template(
    question: str,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot] = None,
    confidence_threshold: float = 0.5,
    trace: Optional[TraceRecorder] = None,
    input_classification: Optional[InputClassification] = None,
    normalized_query: Optional[NormalizedQuery] = None,
    budget_ms: Optional[int] = None,
) -> SelectionTrace:
    started = time.perf_counter()
    cls = input_classification or classify_input(question)
    nq = normalized_query or normalize_query(question, cls)
    total_budget_ms = max(int(budget_ms if budget_ms is not None else settings.llm_budget_ms), 1)
    if nq.intent in _INVENTORY_INTENTS and settings.llm_inventory_budget_ms > 0:
        total_budget_ms = min(total_budget_ms, int(settings.llm_inventory_budget_ms))

    def _remaining_budget_ms() -> int:
        return max(0, total_budget_ms - int((time.perf_counter() - started) * 1000))

    llm_error: Optional[str] = None
    mode = "fallback"
    reason = "fallback selector used"

    provider = selector_provider()
    selector_health_timeout = max(min(float(settings.llm_selector_health_timeout_seconds), 8.0), 0.2)
    if trace:
        trace.annotate("llm.selector.provider", provider.name)
        trace.annotate("llm.selector.timeout_s", settings.llm_selector_timeout_seconds)
        trace.annotate("llm.selector.health_timeout_s", selector_health_timeout)
        trace.annotate("llm.selector.circuit_failures", settings.llm_selector_circuit_failures)
        trace.annotate("llm.selector.circuit_cooldown_s", settings.llm_selector_circuit_cooldown_seconds)
        trace.annotate("llm.selector.budget_ms", total_budget_ms)
        trace.annotate("selection.input_type", cls.input_type.value)
        trace.annotate("selection.normalized_intent", nq.intent)

    bypass_normalizer = bool(
        nq.deterministic_high_confidence
        and nq.candidate_routes
        and (
            nq.derived_template_id is not None
            or bool(nq.contradictions)
            or _normalized_has_bad_pods(nq)
        )
    )
    if bypass_normalizer:
        selected = _selection_from_candidate_route(
            nq.candidate_routes[0],
            cls=cls,
            mode="fallback",
            reason="deterministic normalizer bypass",
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        return SelectionTrace(
            mode="fallback",
            template_id=selected.template_id,
            confidence=float(selected.confidence),
            params=_sanitize_params(selected.params),
            assumptions=list(selected.assumptions or []),
            missing_inputs=list(selected.missing_inputs or []),
            input_type=selected.input_type or cls.input_type.value,
            derived_intent=selected.derived_intent or nq.derived_template_id,
            llm_error=None,
            latency_ms=latency_ms,
            reason="deterministic normalizer bypass",
        )

    llm_selection: Optional[SelectionPayload] = None
    if provider.configured and _remaining_budget_ms() >= 120:
        provider_key = _provider_cache_key(provider)
        circuit = _selector_circuit_status(provider_key)
        if trace:
            trace.annotate("llm.selector.circuit", circuit)
        if circuit.get("open"):
            llm_error = (
                f"selector circuit open ({int(circuit.get('fails', 0))} failures); "
                f"retry after {int(max(float(circuit.get('open_until', 0.0)) - time.time(), 0))}s"
            )
            reason = "llm circuit open"
            health = {"ok": False, "error": llm_error, "latency_ms": 0}
        else:
            health = None
        if health is None:
            health_timeout = min(selector_health_timeout, max(_remaining_budget_ms() / 1000.0, 0.2))
            if trace:
                with trace.span("selector_health"):
                    health = check_llm_health(
                        provider,
                        timeout_s=health_timeout,
                        budget_ms=max(1, _remaining_budget_ms()),
                    )
            else:
                health = check_llm_health(
                    provider,
                    timeout_s=health_timeout,
                    budget_ms=max(1, _remaining_budget_ms()),
                )
        if trace:
            trace.annotate("llm.selector.health", health)
        if health.get("ok"):
            prompt = _build_selector_prompt(question, capability_model, catalog, cls, normalized_query=nq)
            remaining_for_call_ms = _remaining_budget_ms()
            if remaining_for_call_ms < 120:
                llm_error = "selector budget exhausted after health check"
                reason = "llm budget exhausted"
                if trace:
                    trace.annotate("llm.selector.timeout_reason", llm_error)
            else:
                llm_call_timeout = max(
                    0.1,
                    min(
                        float(settings.llm_selector_timeout_seconds),
                        max(float(remaining_for_call_ms) / 1000.0, 0.1),
                    ),
                )
                if trace:
                    trace.annotate("llm.selector.call_timeout_s", llm_call_timeout)
                try:
                    if trace:
                        with trace.span("selector_llm"):
                            raw = provider.generate_json(
                                schema=_selection_schema(),
                                prompt=prompt,
                                timeout_s=max(llm_call_timeout, 0.1),
                            )
                        with trace.span("selection_validate"):
                            normalized = _normalize_selection_raw(raw)
                            normalized = _repair_missing_required_params(
                                normalized,
                                question=question,
                                capability_model=capability_model,
                                catalog=catalog,
                            )
                            llm_selection = SelectionPayload.model_validate(normalized)
                            llm_selection = post_selection_validate_and_repair(
                                question,
                                llm_selection,
                                capability_model,
                                catalog,
                                cls,
                                normalized_query=nq,
                            )
                            _validate_selection(llm_selection)
                    else:
                        raw = provider.generate_json(
                            schema=_selection_schema(),
                            prompt=prompt,
                            timeout_s=max(llm_call_timeout, 0.1),
                        )
                        normalized = _normalize_selection_raw(raw)
                        normalized = _repair_missing_required_params(
                            normalized,
                            question=question,
                            capability_model=capability_model,
                            catalog=catalog,
                        )
                        llm_selection = SelectionPayload.model_validate(normalized)
                        llm_selection = post_selection_validate_and_repair(
                            question,
                            llm_selection,
                            capability_model,
                            catalog,
                            cls,
                            normalized_query=nq,
                        )
                        _validate_selection(llm_selection)
                    if llm_selection.confidence >= confidence_threshold:
                        mode = "llm"
                        reason = llm_selection.routing.reason or "selected by llm"
                        _selector_circuit_record_success(provider_key)
                    else:
                        llm_error = f"low confidence: {llm_selection.confidence:.2f}"
                        reason = "llm confidence below threshold"
                except Exception as exc:
                    llm_error = str(exc)
                    reason = "llm output invalid"
                    circuit_state = _selector_circuit_record_failure(provider_key, llm_error)
                    if trace:
                        trace.annotate("llm.selector.circuit", circuit_state)
        else:
            llm_error = health.get("error") or "llm health check failed"
            reason = "llm unhealthy/slow"
            circuit_state = _selector_circuit_record_failure(provider_key, llm_error)
            if trace:
                trace.annotate("llm.selector.circuit", circuit_state)
                trace.annotate("llm.selector.timeout_reason", llm_error)
    elif provider.configured:
        llm_error = "selector budget exhausted before LLM call"
        reason = "llm budget exhausted"
        if trace:
            trace.annotate("llm.selector.timeout_reason", llm_error)
    else:
        llm_error = "selector provider not configured"
        reason = "llm provider disabled"

    if mode == "llm" and llm_selection is not None:
        params = _sanitize_params(llm_selection.params)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if trace:
            trace.annotate("selection.mode", "llm")
            trace.annotate("selection.template_id", llm_selection.template_id)
        return SelectionTrace(
            mode="llm",
            template_id=llm_selection.template_id,
            confidence=float(llm_selection.confidence),
            params=params,
            assumptions=list(llm_selection.assumptions or []),
            missing_inputs=list(llm_selection.missing_inputs or []),
            input_type=llm_selection.input_type or cls.input_type.value,
            derived_intent=llm_selection.derived_intent,
            llm_error=None,
            latency_ms=latency_ms,
            reason=reason,
        )

    if trace:
        with trace.span("fallback_select"):
            fallback = _fallback_select(question, capability_model, catalog, cls=cls, normalized_query=nq)
    else:
        fallback = _fallback_select(question, capability_model, catalog, cls=cls, normalized_query=nq)

    fallback_params, param_errors = validate_template_params(fallback.template_id, fallback.params)
    if param_errors:
        fallback_params = {"kind_ref": "Pod", "scope": "*", "extras": {"fallback": True}}
        fallback = SelectionPayload(
            template_id="LIST_RESOURCE",
            confidence=0.2,
            params=fallback_params,
            assumptions=["deterministic fallback", "fallback params repaired"],
            missing_inputs=[],
            input_type=cls.input_type.value,
            routing=RoutingInfo(mode="fallback", reason="fallback params repaired"),
        )
    latency_ms = int((time.perf_counter() - started) * 1000)

    if trace:
        trace.annotate("selection.mode", "fallback")
        trace.annotate("selection.template_id", fallback.template_id)
        if llm_error:
            trace.annotate("selection.llm_error", llm_error)
    return SelectionTrace(
        mode="fallback",
        template_id=fallback.template_id,
        confidence=float(fallback.confidence),
        params=_sanitize_params(fallback.params),
        assumptions=list(fallback.assumptions or []),
        missing_inputs=list(fallback.missing_inputs or []),
        input_type=fallback.input_type or cls.input_type.value,
        derived_intent=fallback.derived_intent,
        llm_error=llm_error,
        latency_ms=latency_ms,
        reason=reason,
    )


def maybe_rewrite_answer(
    question: str,
    claim: str,
    *,
    timeout: Optional[float] = None,
    trace: Optional[TraceRecorder] = None,
) -> str:
    provider = rewrite_provider()
    if not provider.configured:
        return claim

    timeout_s = max(float(timeout if timeout is not None else settings.llm_rewrite_timeout_seconds), 0.1)
    if trace:
        trace.annotate("llm.rewrite.provider", provider.name)
        trace.annotate("llm.rewrite.timeout_s", timeout_s)

    health = check_llm_health(
        provider,
        timeout_s=min(timeout_s, 1.0),
        budget_ms=min(settings.llm_budget_ms, 1200),
    )
    if not health.get("ok"):
        if trace:
            trace.annotate("llm.rewrite.health", health)
        return claim

    prompt = json.dumps(
        {
            "instruction": "Rewrite for readability only. Keep facts, numbers, and scope identical.",
            "question": question,
            "source_claim": claim,
        },
        ensure_ascii=True,
    )
    try:  # pragma: no cover
        if trace:
            with trace.span("explainer_llm"):
                rewritten = provider.generate_text(prompt=prompt, timeout_s=timeout_s)
        else:
            rewritten = provider.generate_text(prompt=prompt, timeout_s=timeout_s)
        cleaned = (rewritten or "").strip()
        return cleaned or claim
    except Exception:
        return claim


def llm_status() -> Dict[str, Any]:
    selector = selector_provider()
    rewrite = rewrite_provider()
    selector_health_timeout = max(min(float(settings.llm_selector_health_timeout_seconds), 8.0), 0.2)
    rewrite_health_timeout = max(min(float(settings.llm_rewrite_health_timeout_seconds), 8.0), 0.2)
    selector_health = check_llm_health(
        selector,
        timeout_s=selector_health_timeout,
        budget_ms=settings.llm_budget_ms,
    ) if selector.configured else {"ok": False, "error": "provider not configured", "latency_ms": 0}
    rewrite_health = check_llm_health(
        rewrite,
        timeout_s=rewrite_health_timeout,
        budget_ms=min(settings.llm_budget_ms, 1200),
    ) if rewrite.configured else {"ok": False, "error": "provider not configured", "latency_ms": 0}
    return {
        "template_selector": {
            "provider": selector.name,
            "configured": selector.configured,
            "endpoint": bool(selector.endpoint),
            "model": selector.model,
            "health": selector_health,
        },
        "explainer": {
            "provider": rewrite.name,
            "configured": rewrite.configured,
            "endpoint": bool(rewrite.endpoint),
            "model": rewrite.model,
            "health": rewrite_health,
        },
    }

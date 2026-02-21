from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .input_classifier import InputClassification, InputType
from .schemas import CandidateRoute, Contradiction, NormalizedQuery


_KIND_ALIASES: Dict[str, str] = {
    "service": "Service",
    "services": "Service",
    "svc": "Service",
    "pod": "Pod",
    "pods": "Pod",
    "deployment": "Deployment",
    "deployments": "Deployment",
    "namespace": "Namespace",
    "namespaces": "Namespace",
    "ingress": "Ingress",
    "ingresses": "Ingress",
    "secret": "Secret",
    "secrets": "Secret",
    "event": "Event",
    "events": "Event",
}

_KIND_TOKEN_RE = re.compile(r"\b(service|services|svc|pod|pods|deployment|deployments|namespace|namespaces|ingress|ingresses|secret|secrets|event|events)\b", re.IGNORECASE)
_COUNT_RE = re.compile(r"\b(how many|count|number of|total)\b", re.IGNORECASE)
_LIST_RE = re.compile(r"\b(list|show|which|what are|names?)\b", re.IGNORECASE)
_EXISTS_RE = re.compile(r"\b(do we have|is there|are there|exists?)\b", re.IGNORECASE)
_HOWTO_RE = re.compile(r"\b(how to|how do i|how can i|runbook)\b", re.IGNORECASE)
_SEMANTIC_RE = re.compile(r"\b(search memory|history|similar incident|have we seen|what changed)\b", re.IGNORECASE)
_DIAG_RE = re.compile(r"\b(why|failing|failed|error|issue|not working|backoff|crash|unhealthy)\b", re.IGNORECASE)
_NS_RE = re.compile(r"\b(?:namespace|ns)\s*[:=]?\s*([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b", re.IGNORECASE)
_NS_SHORT_RE = re.compile(r"(?:^|\s)-n\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b", re.IGNORECASE)
_NAME_RE = re.compile(
    r"\b(?:pod|deployment|service|ingress|namespace|configmap|secret|job|cronjob|daemonset|statefulset)"
    r"[/\s:]+([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b",
    re.IGNORECASE,
)

_NS_STOPWORDS = {"we", "i", "you", "they", "he", "she", "it", "our", "my", "your", "their", "all", "any"}
_BAD_STATE_TERMS = [
    "error stage",
    "error state",
    "bad state",
    "failing",
    "failed",
    "broken",
    "unhealthy",
    "not working",
    "not reachable",
    "crashloop",
    "backoff",
    "imagepull",
    "pending",
    "oomkilled",
    "oom",
]
_POD_BAD_DEF = {
    "phase_any_of": ["Pending", "Failed", "Unknown"],
    "ready_condition_false": True,
    "waiting_reason_any_of": [
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "OOMKilled",
        "CreateContainerConfigError",
        "RunContainerError",
    ],
}
_DERIVED_TEMPLATES = {"NAMESPACES_WITHOUT_PODS", "SERVICES_WITHOUT_ENDPOINTS", "PODS_WITH_ANNOTATION"}


def _clean_text(text: str) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _kind_mentions(normalized_text: str) -> List[str]:
    mentions: List[Tuple[int, str]] = []
    for match in _KIND_TOKEN_RE.finditer(normalized_text):
        token = str(match.group(1) or "").lower()
        mapped = _KIND_ALIASES.get(token)
        if mapped:
            mentions.append((match.start(), mapped))
    mentions.sort(key=lambda x: x[0])
    out: List[str] = []
    for _, kind in mentions:
        if kind not in out:
            out.append(kind)
    return out


def _extract_scope(question: str, cls: InputClassification) -> Dict[str, Optional[str]]:
    namespace = cls.likely_namespace
    if isinstance(namespace, str) and namespace.lower() in _NS_STOPWORDS:
        namespace = None
    name = cls.likely_name
    match = _NS_RE.search(question)
    if match:
        token = match.group(1)
        if token and token.lower() not in _NS_STOPWORDS:
            namespace = token
    short = _NS_SHORT_RE.search(question)
    if short:
        token = short.group(1)
        if token and token.lower() not in _NS_STOPWORDS:
            namespace = token
    nmatch = _NAME_RE.search(question)
    if nmatch:
        name = nmatch.group(1)
    return {"namespace": namespace, "name": name}


def _route_inventory(kind: str, scope: Dict[str, Optional[str]], normalized_text: str, notes: List[str]) -> CandidateRoute:
    asks_count = bool(_COUNT_RE.search(normalized_text))
    asks_list = bool(_LIST_RE.search(normalized_text))
    asks_exists = bool(_EXISTS_RE.search(normalized_text))
    namespace = scope.get("namespace")
    scope_val = "*" if not namespace else "namespaced"
    if kind == "Namespace":
        scope_val = "cluster"

    if asks_count and asks_list:
        notes.append("inventory_count_and_list_phrase")
        return CandidateRoute(
            template_id="LIST_RESOURCE",
            params={
                "kind_ref": kind,
                "namespace": namespace,
                "scope": scope_val,
                "extras": {"normalized_route": True, "include_count": True},
            },
            score=0.86,
            reasons=["count + names/list phrasing", f"noun preserved as {kind}"],
        )
    if asks_count:
        notes.append("inventory_count_phrase")
        return CandidateRoute(
            template_id="COUNT_RESOURCE",
            params={"kind_ref": kind, "namespace": namespace, "scope": scope_val, "extras": {"normalized_route": True}},
            score=0.82,
            reasons=["explicit count phrasing", f"noun preserved as {kind}"],
        )
    if asks_exists:
        notes.append("inventory_exists_phrase")
        return CandidateRoute(
            template_id="EXISTS_RESOURCE",
            params={
                "kind_ref": kind,
                "name": scope.get("name"),
                "namespace": namespace,
                "scope": scope_val,
                "extras": {"normalized_route": True},
            },
            score=0.8,
            reasons=["explicit existence phrasing", f"noun preserved as {kind}"],
        )
    if asks_list:
        notes.append("inventory_list_phrase")
    return CandidateRoute(
        template_id="LIST_RESOURCE",
        params={"kind_ref": kind, "namespace": namespace, "scope": scope_val, "extras": {"normalized_route": True}},
        score=0.78,
        reasons=["inventory default", f"noun preserved as {kind}"],
    )


def normalize_query(question: str, cls: InputClassification) -> NormalizedQuery:
    raw = str(question or "")
    normalized_text = _clean_text(raw)
    notes: List[str] = []
    routes: List[CandidateRoute] = []
    contradictions: List[Contradiction] = []
    scope = _extract_scope(raw, cls)
    mentions = _kind_mentions(normalized_text)
    primary_kind = mentions[0] if mentions else (cls.likely_kind if isinstance(cls.likely_kind, str) else None)
    if mentions:
        notes.append(f"primary_kind={mentions[0]}")
    if len(mentions) > 1:
        notes.append("additional_kinds=" + ",".join(mentions[1:]))

    has_bad_state = any(term in normalized_text for term in _BAD_STATE_TERMS)
    asks_count = bool(_COUNT_RE.search(normalized_text))
    asks_howto = bool(_HOWTO_RE.search(normalized_text))
    asks_semantic = bool(_SEMANTIC_RE.search(normalized_text))

    # Artifact inputs should prefer explain/log templates.
    if cls.input_type in {InputType.LOGS, InputType.KUBECTL_OUTPUT, InputType.YAML, InputType.MIXED}:
        notes.append(f"artifact_input={cls.input_type.value}")
        routes.append(
            CandidateRoute(
                template_id="LOG_VALIDATE_POD" if scope.get("name") else "LOG_EXPLAIN",
                params={
                    "raw_text": raw,
                    "kind_ref": primary_kind or "Pod",
                    "name": scope.get("name"),
                    "namespace": scope.get("namespace"),
                    "time_window": "7d",
                    "extras": {"normalized_route": True},
                },
                score=0.9,
                reasons=["artifact input classification"],
            )
        )

    # Deterministic direct routes for stable operational classes.
    if re.search(r"\b(cluster health|overall cluster health|cluster status|cluster safety-net)\b", normalized_text) or re.search(
        r"\b(anything not working in cluster|cluster warnings)\b", normalized_text
    ):
        routes.append(
            CandidateRoute(
                template_id="CLUSTER_HEALTH_SUMMARY",
                params={"scope": "*", "extras": {"normalized_route": True}},
                score=0.96,
                reasons=["cluster health phrase"],
            )
        )
    if re.search(r"\bnamespace\b.*\bhealth summary\b", normalized_text) and scope.get("namespace"):
        routes.append(
            CandidateRoute(
                template_id="NAMESPACE_HEALTH_SUMMARY",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.94,
                reasons=["namespace health phrase"],
            )
        )
    if re.search(r"\b(top warning|warning events|warning reasons|warnings leaderboard|warn reasons)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="TOP_WARNINGS_EVENTS",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.92,
                reasons=["warning events summary phrase"],
            )
        )
    if re.search(r"\bworkload(s)?\b.*\b(not ready|readiness|failing readiness|unhealthy)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="WORKLOAD_NOT_READY_SUMMARY",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.93,
                reasons=["workload readiness phrase"],
            )
        )
    if re.search(r"\bhpa\b|\bautoscaler\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="HPA_STATUS",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.91,
                reasons=["hpa/autoscaler phrase"],
            )
        )
    if re.search(r"\b(job|cronjob)\b.*\b(fail|failure|failed)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="JOB_CRONJOB_FAILURES",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.91,
                reasons=["job/cronjob failure phrase"],
            )
        )
    if re.search(r"\bpvc(s)?\b.*\b(pending|stuck)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="PVC_PENDING_DIAGNOSE",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.93,
                reasons=["pvc pending phrase"],
            )
        )
    if re.search(r"\bpv\b.*\b(binding|phase|bound|available)\b|\bpersistent volume\b.*\b(status|binding)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="PV_BINDING_SUMMARY",
                params={"scope": "*", "extras": {"normalized_route": True}},
                score=0.93,
                reasons=["pv binding phrase"],
            )
        )
    if re.search(r"\bimage pull\b.*\b(error|errors|fail|failed)\b|\b(imagepullbackoff|errimagepull)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="IMAGE_PULL_ERRORS",
                params={"namespace": scope.get("namespace"), "extras": {"normalized_route": True}},
                score=0.94,
                reasons=["image pull failure phrase"],
            )
        )

    # Derived relational patterns.
    if re.search(r"\b(namespace|namespaces)\b.*\b(without|no|does not have)\b.*\bpod", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="NAMESPACES_WITHOUT_PODS",
                params={"scope": "*", "extras": {"normalized_route": True}},
                score=0.95,
                reasons=["detected namespace-without-pods relation"],
            )
        )
    if re.search(
        r"\b(service|services|svc)\b.*\b(without|no|zero|missing|endpointless)\b.*\b(endpoint|endpoints|endpointslice)",
        normalized_text,
    ) or re.search(r"\b(endpointless)\s+(service|services|svc)\b", normalized_text):
        routes.append(
            CandidateRoute(
                template_id="SERVICES_WITHOUT_ENDPOINTS",
                params={"scope": "*", "extras": {"normalized_route": True, "primary_kind": "Service"}},
                score=0.95,
                reasons=["detected service-without-endpoints relation"],
            )
        )

    # Contradiction map: service noun + pod-specific state terms.
    if primary_kind == "Service" and has_bad_state:
        contradictions.append(
            Contradiction(
                rule_id="SERVICE_HAS_NO_PHASE",
                message="Service resources do not have pod phase/error-stage semantics.",
                severity="WARN",
                suggested_templates=["SERVICES_WITHOUT_ENDPOINTS"],
                preserve_kind=True,
            )
        )
        routes.append(
            CandidateRoute(
                template_id="SERVICES_WITHOUT_ENDPOINTS",
                params={
                    "scope": "*",
                    "extras": {"normalized_route": True, "contradiction_rule": "SERVICE_HAS_NO_PHASE", "primary_kind": "Service"},
                },
                score=0.97,
                reasons=["contradiction repair", "noun preservation for Service", "mapped to closest deterministic derived template"],
            )
        )
        notes.append("contradiction:SERVICE_HAS_NO_PHASE")

    if primary_kind == "Pod" and has_bad_state:
        routes.append(
            CandidateRoute(
                template_id="COUNT_RESOURCE",
                params={
                    "kind_ref": "Pod",
                    "namespace": scope.get("namespace"),
                    "scope": "*" if not scope.get("namespace") else "namespaced",
                    "extras": {"normalized_route": True, "bad_pods": True, "bad_pod_definition": _POD_BAD_DEF},
                },
                score=0.93 if asks_count else 0.88,
                reasons=["pod bad-state phrase", "deterministic bad pod aggregation"],
            )
        )
        notes.append("bad_state:pod")

    # Preserve noun for normal inventory routes when no stronger derived path exists.
    if primary_kind and not routes:
        routes.append(_route_inventory(primary_kind, scope, normalized_text, notes))

    if asks_howto:
        routes.append(
            CandidateRoute(
                template_id="HOWTO_GENERIC",
                params={"scope": "cluster", "extras": {"normalized_route": True}},
                score=0.85,
                reasons=["howto phrase"],
            )
        )
    if asks_semantic:
        routes.append(
            CandidateRoute(
                template_id="SEMANTIC_SEARCH",
                params={"query_text": raw, "time_window": "7d", "top_k": 6, "extras": {"normalized_route": True}},
                score=0.7,
                reasons=["semantic/history phrase"],
            )
        )

    # Fallback to unknown inventory list when no deterministic signal exists.
    if not routes:
        routes.append(
            CandidateRoute(
                template_id="LIST_RESOURCE",
                params={"kind_ref": primary_kind or "Pod", "scope": "*", "extras": {"normalized_route": True}},
                score=0.4,
                reasons=["low-confidence default"],
            )
        )
        notes.append("default_route")

    routes = sorted(routes, key=lambda r: float(r.score), reverse=True)
    best = routes[0]
    ambiguous = len(routes) > 1 and abs(float(routes[0].score) - float(routes[1].score)) < 0.1 and not contradictions
    deterministic_high_confidence = bool(float(best.score) >= 0.75 and not ambiguous)

    if best.template_id in {"COUNT_RESOURCE", "LIST_RESOURCE", "EXISTS_RESOURCE"}:
        intent = "INVENTORY_COUNT" if best.template_id == "COUNT_RESOURCE" else "INVENTORY_LIST"
    elif best.template_id in _DERIVED_TEMPLATES:
        intent = "DERIVED"
    elif best.template_id in {"LOG_EXPLAIN", "LOG_VALIDATE_POD", "POD_DIAGNOSE", "DIAGNOSE_WORKLOAD"}:
        intent = "DIAGNOSE"
    elif best.template_id in {"SEMANTIC_SEARCH", "SIMILAR_INCIDENTS", "WHAT_CHANGED_RESOURCE"}:
        intent = "SEMANTIC_SEARCH"
    elif best.template_id in {"HOWTO_GENERIC", "RBAC_DENIED_HELP"}:
        intent = "HOWTO"
    else:
        intent = "UNKNOWN"

    return NormalizedQuery(
        raw=raw,
        input_type=cls.input_type.value,
        primary_kind=primary_kind,
        intent=intent,
        confidence=float(best.score),
        derived_template_id=best.template_id if best.template_id in _DERIVED_TEMPLATES else None,
        params=dict(best.params or {}),
        contradictions=contradictions,
        notes=notes + [f"top_route={best.template_id}", f"top_score={best.score:.2f}"],
        candidate_routes=routes,
        deterministic_high_confidence=deterministic_high_confidence,
        ambiguous=ambiguous,
    )

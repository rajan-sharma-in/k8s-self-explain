from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from kubernetes.client import ApiException

from .capability_model import ClusterCapabilityModel
from .errors import format_api_exception_text
from .k8s_client import K8sClient
from .llm_selector import llm_status
from .memory.retrieve import memory_readiness


def _kind_ref(resource: Dict[str, Any]) -> str:
    group = resource.get("group") or ""
    version = resource.get("version") or "v1"
    plural = resource.get("plural")
    if group:
        return f"{group}/{version}/{plural}"
    return f"{version}/{plural}"


def build_coverage_report(
    *,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
) -> Dict[str, Any]:
    rows = capability_model.list_api_resources()
    listables = [r for r in rows if "list" in (r.get("verbs") or [])]

    denied: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    ok = 0
    queryable_primitives = {
        "CAP_CHECK",
        "RESOLVE",
        "LIST",
        "GET",
        "EVENTS",
        "LOGS",
        "OWNER_CHAIN",
        "RELATED",
        "AGGREGATE",
        "SNAPSHOT",
        "DIFF",
        "CAPABILITIES",
        "MEMORY_CHECK",
        "MEMORY_SEARCH",
        "MEMORY_TIMELINE",
        "LOG_PARSE",
    }

    for row in listables:
        ref = _kind_ref(row)
        ns_scope = "*" if row.get("namespaced") else None
        try:
            _ = k8s.list_any(ref, namespace=ns_scope, limit=1)
            ok += 1
        except ApiException as exc:
            payload = {
                "kind": row.get("kind"),
                "group": row.get("group"),
                "version": row.get("version"),
                "resource": row.get("plural"),
                "error": format_api_exception_text(exc, kind=str(row.get("kind"))),
            }
            if getattr(exc, "status", None) == 403:
                denied.append(payload)
            else:
                errors.append(payload)

    return {
        "total_resources": len(rows),
        "listable_total": len(listables),
        "listable_ok": ok,
        "listable_rbac_denied": len(denied),
        "listable_errors": len(errors),
        "top_denied_resources": denied[:20],
        "top_error_resources": errors[:20],
        "queryable_primitives": sorted(queryable_primitives),
        "queryable_coverage_ratio": f"{ok}/{len(listables) if listables else 1}",
    }


def _rbac_patch_for_logs() -> str:
    return (
        "proposed patch:\n```yaml\n"
        "apiVersion: rbac.authorization.k8s.io/v1\n"
        "kind: ClusterRole\n"
        "metadata:\n"
        "  name: brain-readonly-diagnostics\n"
        "rules:\n"
        "- apiGroups: [\"\"]\n"
        "  resources: [\"pods\", \"pods/log\", \"events\", \"namespaces\", \"nodes\"]\n"
        "  verbs: [\"get\", \"list\", \"watch\"]\n"
        "---\n"
        "apiVersion: rbac.authorization.k8s.io/v1\n"
        "kind: ClusterRoleBinding\n"
        "metadata:\n"
        "  name: brain-readonly-diagnostics-binding\n"
        "subjects:\n"
        "- kind: ServiceAccount\n"
        "  name: <brain-sa>\n"
        "  namespace: <brain-namespace>\n"
        "roleRef:\n"
        "  apiGroup: rbac.authorization.k8s.io\n"
        "  kind: ClusterRole\n"
        "  name: brain-readonly-diagnostics\n"
        "```"
    )


def detect_prerequisites(
    *,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    memory_status: Optional[Any] = None,
) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    recommendations: List[str] = []

    resources = capability_model.list_api_resources()
    metrics_resources = [r for r in resources if (r.get("group") or "") == "metrics.k8s.io" and "list" in (r.get("verbs") or [])]
    metrics_available = len(metrics_resources) > 0
    findings.append({"name": "metrics_api", "status": "OK" if metrics_available else "MISSING", "details": "metrics.k8s.io API group"})
    if not metrics_available:
        recommendations.append("Install Metrics Server to enable pod/node metrics-based diagnosis.")

    memory = memory_readiness() if memory_status is None else memory_status
    findings.append(
        {
            "name": "semantic_memory",
            "status": "OK" if memory.ready else "MISSING",
            "details": memory.error or f"provider={memory.embeddings_provider}, collection={memory.collection}",
        }
    )
    if not memory.ready:
        recommendations.extend(memory.recommendations or [])
        if memory.enabled:
            recommendations.append("MEMORY_ENABLED=true but embeddings/Qdrant are not ready. Verify EMBEDDINGS_PROVIDER, EMBEDDING_ENDPOINT, and QDRANT_URL.")
        recommendations.append("Run `make ingest` after memory dependencies are ready.")

    # Events access
    try:
        k8s.list_any("Event", namespace="*", limit=1)
        findings.append({"name": "events_access", "status": "OK", "details": "Can list events cluster-wide"})
    except ApiException as exc:
        status = "RBAC_DENIED" if getattr(exc, "status", None) == 403 else "ERROR"
        findings.append({"name": "events_access", "status": status, "details": format_api_exception_text(exc, kind="Event", namespace="*")})
        if status == "RBAC_DENIED":
            recommendations.append("Grant read-only access to events (`get/list/watch events`) for diagnostics.")

    # Logs access
    try:
        pods = k8s.list_any("Pod", namespace="*", limit=5)
        if not pods:
            findings.append({"name": "logs_access", "status": "UNKNOWN", "details": "No pods available to test log access"})
        else:
            m = (pods[0].get("metadata") or {}) if isinstance(pods[0], dict) else {}
            pod_name = m.get("name")
            pod_ns = m.get("namespace")
            if pod_name and pod_ns:
                k8s.get_pod_logs_tail(namespace=pod_ns, pod=pod_name, lines=1)
                findings.append({"name": "logs_access", "status": "OK", "details": f"Can read logs for {pod_ns}/{pod_name}"})
            else:
                findings.append({"name": "logs_access", "status": "UNKNOWN", "details": "Pod metadata unavailable in list response"})
    except ApiException as exc:
        status = "RBAC_DENIED" if getattr(exc, "status", None) == 403 else "ERROR"
        findings.append({"name": "logs_access", "status": status, "details": format_api_exception_text(exc, kind="Pod", namespace="*")})
        if status == "RBAC_DENIED":
            recommendations.append("Grant read-only access to pod logs (`get/list/watch pods`, `get pods/log`).")

    # Node access
    try:
        k8s.list_any("Node", namespace=None, limit=1)
        findings.append({"name": "node_access", "status": "OK", "details": "Can list nodes"})
    except ApiException as exc:
        status = "RBAC_DENIED" if getattr(exc, "status", None) == 403 else "ERROR"
        findings.append({"name": "node_access", "status": status, "details": format_api_exception_text(exc, kind="Node")})
        if status == "RBAC_DENIED":
            recommendations.append("Grant read-only access to nodes (`get/list/watch nodes`) to diagnose scheduling and node conditions.")

    # Optional Prometheus/Grafana heuristic
    try:
        svcs = k8s.list_any("Service", namespace="*", limit=200)
        names = []
        for svc in svcs:
            meta = (svc.get("metadata") or {}) if isinstance(svc, dict) else {}
            names.append(str(meta.get("name") or "").lower())
        has_prom = any("prometheus" in n for n in names)
        has_graf = any("grafana" in n for n in names)
        findings.append(
            {
                "name": "observability_services",
                "status": "OK" if (has_prom or has_graf) else "MISSING",
                "details": f"prometheus={has_prom}, grafana={has_graf}",
            }
        )
    except ApiException as exc:
        findings.append(
            {
                "name": "observability_services",
                "status": "ERROR",
                "details": format_api_exception_text(exc, kind="Service", namespace="*"),
            }
        )

    if any(f.get("name") in {"events_access", "logs_access", "node_access"} and f.get("status") == "RBAC_DENIED" for f in findings):
        recommendations.append(_rbac_patch_for_logs())

    return {
        "findings": findings,
        "recommendations": recommendations,
    }


def build_capabilities_snapshot(
    *,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
) -> Dict[str, Any]:
    coverage = build_coverage_report(k8s=k8s, capability_model=capability_model)
    memory = memory_readiness()
    prereq = detect_prerequisites(k8s=k8s, capability_model=capability_model, memory_status=memory)
    return {
        "discovery_summary": {
            "cluster_context": capability_model.cluster_context,
            "api_resources": len(capability_model.api_resources),
            "crds": len(capability_model.crds),
        },
        "llm_status": llm_status(),
        "memory_status": memory.model_dump(),
        "coverage_report": coverage,
        "prerequisites": prereq,
    }

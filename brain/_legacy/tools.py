from __future__ import annotations

from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
from datetime import datetime, timezone

from kubernetes.client import ApiException

from ..k8s_client import K8sClient


def now_ts():
    return datetime.now(timezone.utc).timestamp()


@dataclass
class EvidenceItem:
    evidence_id: str
    type: str
    subject: Dict[str, Any]
    ts: float
    content: str
    source: str


@dataclass
class ToolGap:
    code: str
    message: str
    suggested_fix: Optional[str] = None


@dataclass
class ToolResult:
    success: bool
    data: Any = None
    evidence: List[EvidenceItem] = field(default_factory=list)
    gaps: List[ToolGap] = field(default_factory=list)


def _ev_id(prefix: str) -> str:
    return f"{prefix}-{int(now_ts()*1000)}"


# ----------------------- Tool implementations -----------------------
def k8s_lookup_object(k8s: K8sClient, kind: str, name: str, namespace: Optional[str]) -> ToolResult:
    try:
        obj = k8s.get_object(kind, name, namespace)
        meta = obj.metadata
        content = f"{kind} {meta.name} phase={getattr(getattr(obj, 'status', None), 'phase', '?')} ready={getattr(getattr(obj, 'status', None), 'ready', '?')}"
        ev = EvidenceItem(
            evidence_id=_ev_id("obj"),
            type=f"{kind.lower()}_status",
            subject={"kind": kind, "name": meta.name, "namespace": getattr(meta, 'namespace', None)},
            ts=now_ts(),
            content=content,
            source="k8s_api",
        )
        return ToolResult(success=True, data=obj, evidence=[ev])
    except ApiException as exc:
        gap = ToolGap(code="NOT_FOUND" if exc.status == 404 else "API_ERROR", message=str(exc))
        return ToolResult(success=False, gaps=[gap])


def k8s_list_objects(k8s: K8sClient, kind: str, namespace: Optional[str] = None) -> ToolResult:
    try:
        items = k8s.list_kind(kind, namespace=namespace)
        ev_list = []
        for obj in items:
            meta = obj.metadata
            ev_list.append(
                EvidenceItem(
                    evidence_id=_ev_id("list"),
                    type=f"{kind.lower()}_list",
                    subject={"kind": kind, "name": meta.name, "namespace": getattr(meta, 'namespace', None)},
                    ts=now_ts(),
                    content="listed",
                    source="k8s_api",
                )
            )
        return ToolResult(success=True, data=items, evidence=ev_list)
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


def k8s_get_events_for_object(k8s: K8sClient, uid: str, namespace: Optional[str]) -> ToolResult:
    try:
        events = k8s.get_events_for_uid(uid, namespace=namespace)
        ev_items = []
        for e in events:
            ev_items.append(
                EvidenceItem(
                    evidence_id=_ev_id("event"),
                    type="event",
                    subject={"kind": e.involved_object.kind, "name": e.involved_object.name, "namespace": e.metadata.namespace},
                    ts=now_ts(),
                    content=f"{e.reason}: {e.message}",
                    source="k8s_api",
                )
            )
        return ToolResult(success=True, data=events, evidence=ev_items)
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


def k8s_get_pod_logs_tail(k8s: K8sClient, namespace: str, pod: str, container: Optional[str], lines: int = 80) -> ToolResult:
    try:
        logs = k8s.get_pod_logs_tail(namespace, pod, container, lines)
        ev = EvidenceItem(
            evidence_id=_ev_id("logs"),
            type="pod_logs",
            subject={"kind": "Pod", "name": pod, "namespace": namespace},
            ts=now_ts(),
            content=logs[-800:],  # cap content
            source="k8s_api",
        )
        return ToolResult(success=True, data=logs, evidence=[ev])
    except ApiException as exc:
        code = "PERMISSION_DENIED" if exc.status == 403 else "API_ERROR"
        return ToolResult(success=False, gaps=[ToolGap(code=code, message=str(exc))])


def k8s_describe_service(k8s: K8sClient, namespace: str, name: str) -> ToolResult:
    try:
        svc = k8s.get_object("service", name, namespace)
        status = svc.status.load_balancer.ingress if svc.status and svc.status.load_balancer else []
        pending = "pending" if not status else "assigned"
        content = f"Service {name} type={svc.spec.type} lb_status={pending}"
        ev = EvidenceItem(
            evidence_id=_ev_id("svc"),
            type="service_status",
            subject={"kind": "Service", "name": name, "namespace": namespace},
            ts=now_ts(),
            content=content,
            source="k8s_api",
        )
        return ToolResult(success=True, data=svc, evidence=[ev])
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


def k8s_list_ingressclasses(k8s: K8sClient) -> ToolResult:
    try:
        ics = k8s.list_kind("ingressclass")
        evs = [
            EvidenceItem(
                evidence_id=_ev_id("ic"),
                type="ingressclass",
                subject={"kind": "IngressClass", "name": ic.metadata.name, "namespace": None},
                ts=now_ts(),
                content=f"controller={ic.spec.controller}" if getattr(ic, "spec", None) else "controller=?",
                source="k8s_api",
            )
            for ic in ics
        ]
        return ToolResult(success=True, data=ics, evidence=evs)
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


def k8s_count_pods_by_phase(k8s: K8sClient, namespace: Optional[str] = None) -> ToolResult:
    try:
        pods = k8s.list_kind("pod", namespace=namespace)
        counts = {}
        for p in pods:
            phase = getattr(p.status, "phase", "Unknown")
            counts[phase] = counts.get(phase, 0) + 1
        ev = EvidenceItem(
            evidence_id=_ev_id("podcount"),
            type="pod_count",
            subject={"kind": "Pod", "name": "*", "namespace": namespace or "*"},
            ts=now_ts(),
            content=str(counts),
            source="k8s_api",
        )
        return ToolResult(success=True, data=counts, evidence=[ev])
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


def k8s_list_services_loadbalancer_pending(k8s: K8sClient, namespace: Optional[str] = None) -> ToolResult:
    try:
        svcs = k8s.list_kind("service", namespace=namespace)
        pending = []
        evs = []
        for s in svcs:
            if s.spec.type != "LoadBalancer":
                continue
            status = s.status.load_balancer.ingress if s.status and s.status.load_balancer else []
            if not status:
                pending.append(s)
                evs.append(
                    EvidenceItem(
                        evidence_id=_ev_id("lbpending"),
                        type="service_lb_pending",
                        subject={"kind": "Service", "name": s.metadata.name, "namespace": s.metadata.namespace},
                        ts=now_ts(),
                        content="LoadBalancer pending (no ingress assigned)",
                        source="k8s_api",
                    )
                )
        return ToolResult(success=True, data=pending, evidence=evs)
    except ApiException as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="API_ERROR", message=str(exc))])


# Optional vector search placeholder
def vector_search(vector_client, query: str, top_k: int = 6):
    if vector_client is None:
        return ToolResult(success=False, gaps=[ToolGap(code="VECTOR_DISABLED", message="Vector client not configured")])
    try:
        hits = vector_client.search(query, top_k=top_k)
        evs = []
        for h in hits:
            evs.append(
                EvidenceItem(
                    evidence_id=_ev_id("vec"),
                    type="vector_hit",
                    subject={"kind": h.get("kind"), "name": h.get("name"), "namespace": h.get("namespace")},
                    ts=now_ts(),
                    content=h.get("text", "")[:200],
                    source="vector",
                )
            )
        return ToolResult(success=True, data=hits, evidence=evs)
    except Exception as exc:
        return ToolResult(success=False, gaps=[ToolGap(code="VECTOR_ERROR", message=str(exc))])

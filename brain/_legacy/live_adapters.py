from __future__ import annotations

from collections import defaultdict
from typing import Dict

from kubernetes.client import ApiException

from ..config import settings
from .kube import get_clients


def count_pods():
    """
    Return total pod count and per-namespace breakdown.
    """
    core_api, _, _, _ = get_clients()
    pods = (
        core_api.list_pod_for_all_namespaces().items
        if settings.scope_all
        else core_api.list_namespaced_pod(namespace=settings.namespace).items
    )
    total = len(pods)
    per_ns: Dict[str, int] = defaultdict(int)
    for pod in pods:
        per_ns[pod.metadata.namespace or "<unknown>"] += 1
    return {"total": total, "per_namespace": dict(per_ns)}


def count_workloads():
    """
    Counts deployments, daemonsets, statefulsets across namespaces/scope.
    """
    _, apps_api, _, batch_api = get_clients()
    list_ns = settings.namespace

    def list_all_or_ns(fn_ns, fn_all):
        return fn_all().items if settings.scope_all else fn_ns(namespace=list_ns).items

    deps = list_all_or_ns(apps_api.list_namespaced_deployment, apps_api.list_deployment_for_all_namespaces)
    dsets = list_all_or_ns(apps_api.list_namespaced_daemon_set, apps_api.list_daemon_set_for_all_namespaces)
    ssets = list_all_or_ns(apps_api.list_namespaced_stateful_set, apps_api.list_stateful_set_for_all_namespaces)
    jobs = list_all_or_ns(batch_api.list_namespaced_job, batch_api.list_job_for_all_namespaces)

    return {
        "deployments": len(deps),
        "daemonsets": len(dsets),
        "statefulsets": len(ssets),
        "jobs": len(jobs),
    }


def count_services():
    core_api, _, _, _ = get_clients()
    svcs = (
        core_api.list_service_for_all_namespaces().items
        if settings.scope_all
        else core_api.list_namespaced_service(namespace=settings.namespace).items
    )
    return {"services": len(svcs)}


def count_nodes():
    core_api, _, _, _ = get_clients()
    nodes = core_api.list_node().items
    ready = [n for n in nodes if any(c.type == "Ready" and c.status == "True" for c in (n.status.conditions or []))]
    return {"nodes": len(nodes), "ready_nodes": len(ready)}


def pod_restart_summary(top_n: int = 5):
    """
    Returns pods with highest restart counts.
    """
    core_api, _, _, _ = get_clients()
    pods = (
        core_api.list_pod_for_all_namespaces().items
        if settings.scope_all
        else core_api.list_namespaced_pod(namespace=settings.namespace).items
    )
    items = []
    for pod in pods:
        restarts = sum((cs.restart_count or 0) for cs in (pod.status.container_statuses or []))
        if restarts > 0:
            items.append(
                {
                    "name": pod.metadata.name,
                    "namespace": pod.metadata.namespace or "<unknown>",
                    "restarts": restarts,
                    "phase": pod.status.phase,
                }
            )
    items = sorted(items, key=lambda x: x["restarts"], reverse=True)[:top_n]
    return items


def list_services(max_items: int = 20):
    core_api, _, _, _ = get_clients()
    svcs = (
        core_api.list_service_for_all_namespaces().items
        if settings.scope_all
        else core_api.list_namespaced_service(namespace=settings.namespace).items
    )
    out = []
    for svc in svcs[:max_items]:
        ports = [f"{p.port}->{p.target_port}" for p in svc.spec.ports]
        out.append(
            {
                "name": svc.metadata.name,
                "namespace": svc.metadata.namespace or "<unknown>",
                "type": svc.spec.type,
                "ports": ports,
            }
        )
    return out


def list_deployments(max_items: int = 20):
    _, apps_api, _, _ = get_clients()
    deps = (
        apps_api.list_deployment_for_all_namespaces().items
        if settings.scope_all
        else apps_api.list_namespaced_deployment(namespace=settings.namespace).items
    )
    out = []
    for dep in deps[:max_items]:
        st = dep.status
        out.append(
            {
                "name": dep.metadata.name,
                "namespace": dep.metadata.namespace or "<unknown>",
                "ready": st.ready_replicas or 0,
                "desired": dep.spec.replicas or 0,
            }
        )
    return out


def health_summary():
    nodes_info = count_nodes()
    restarts = pod_restart_summary()
    events = tail_events(limit=5)
    summary = {
        "nodes_ready": f"{nodes_info['ready_nodes']}/{nodes_info['nodes']}",
        "restarting_pods": restarts,
        "recent_events": events,
    }
    return summary


def tail_events(limit: int = 20):
    """
    Return recent events text (bounded).
    """
    core_api, _, _, _ = get_clients()
    events = (
        core_api.list_event_for_all_namespaces().items
        if settings.scope_all
        else core_api.list_namespaced_event(namespace=settings.namespace).items
    )
    def _ts(ev):
        for attr in ("last_timestamp", "event_time", "first_timestamp", "metadata"):
            v = getattr(ev, attr, None)
            if callable(v):
                v = v()
            if v is None:
                continue
            if hasattr(v, "timestamp"):
                return v.timestamp()
            return v
        return 0

    events = sorted(events, key=_ts)
    tail = events[-limit:]
    out = []
    for ev in tail:
        involved = ev.involved_object
        out.append(
            {
                "name": ev.metadata.name,
                "namespace": ev.metadata.namespace or getattr(involved, "namespace", "<unknown>"),
                "reason": ev.reason,
                "type": ev.type,
                "message": ev.message,
                "involved": f"{involved.kind}/{involved.name}",
            }
        )
    return out


def tail_pod_logs(pod_name: str, namespace: str, tail_lines: int = 200) -> str:
    """
    Best-effort logs fetch with bounds.
    """
    core_api, _, _, _ = get_clients()
    try:
        return core_api.read_namespaced_pod_log(
            name=pod_name, namespace=namespace, tail_lines=tail_lines
        )
    except ApiException as exc:  # pragma: no cover
        return f"<log fetch failed: {exc}>"

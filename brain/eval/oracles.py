from __future__ import annotations

from typing import Any, Dict, List, Tuple

from ..k8s_client import K8sClient


_BAD_PHASES = {"pending", "failed", "unknown"}
_BAD_REASONS = {
    "crashloopbackoff",
    "imagepullbackoff",
    "errimagepull",
    "oomkilled",
    "createcontainerconfigerror",
    "runcontainererror",
}


def _list(k8s: K8sClient, kind_ref: str, namespace: str = "*") -> List[Dict[str, Any]]:
    ns = namespace or "*"
    return list(k8s.list_any(kind_ref, namespace=ns))


def _meta(obj: Dict[str, Any]) -> Dict[str, Any]:
    meta = obj.get("metadata") or {}
    return {"name": meta.get("name"), "namespace": meta.get("namespace")}


def _pod_state_reasons(status: Dict[str, Any]) -> List[str]:
    reasons: List[str] = []
    for key in ("initContainerStatuses", "containerStatuses"):
        for row in list(status.get(key) or []):
            state = row.get("state") or {}
            waiting = state.get("waiting") or {}
            terminated = state.get("terminated") or {}
            if waiting.get("reason"):
                reasons.append(str(waiting.get("reason")))
            if terminated.get("reason"):
                reasons.append(str(terminated.get("reason")))
            last = row.get("lastState") or {}
            lw = (last.get("waiting") or {}).get("reason")
            lt = (last.get("terminated") or {}).get("reason")
            if lw:
                reasons.append(str(lw))
            if lt:
                reasons.append(str(lt))
    return reasons


def inventory_count_oracle(k8s: K8sClient, *, kind_ref: str, namespace: str = "*") -> Dict[str, Any]:
    items = _list(k8s, kind_ref, namespace=namespace)
    return {"count": len(items), "kind": kind_ref, "namespace": namespace or "*"}


def pods_bad_summary_oracle(k8s: K8sClient, *, namespace: str = "*") -> Dict[str, Any]:
    items = _list(k8s, "Pod", namespace=namespace)
    by_phase: Dict[str, int] = {}
    by_wait: Dict[str, int] = {}
    not_ready = 0
    bad = 0
    for pod in items:
        status = pod.get("status") or {}
        phase = str(status.get("phase") or "Unknown")
        ready_false = False
        for cond in list(status.get("conditions") or []):
            if str(cond.get("type") or "").lower() == "ready" and str(cond.get("status") or "").lower() in {"false", "unknown"}:
                ready_false = True
                break
        reasons = [r for r in _pod_state_reasons(status) if r.lower() in _BAD_REASONS]
        is_bad = phase.lower() in _BAD_PHASES or ready_false or bool(reasons)
        if not is_bad:
            continue
        bad += 1
        by_phase[phase] = by_phase.get(phase, 0) + 1
        if ready_false:
            not_ready += 1
        for reason in reasons:
            by_wait[reason] = by_wait.get(reason, 0) + 1
    return {
        "total_bad": bad,
        "total_pods": len(items),
        "by_phase": by_phase,
        "by_waiting_reason": by_wait,
        "not_ready_count": not_ready,
    }


def services_without_endpoints_oracle(k8s: K8sClient, *, namespace: str = "*") -> Dict[str, Any]:
    services = _list(k8s, "Service", namespace=namespace)
    try:
        endpoint_kind = "EndpointSlice"
        endpoints = _list(k8s, endpoint_kind, namespace=namespace)
    except Exception:
        endpoint_kind = "Endpoints"
        endpoints = _list(k8s, endpoint_kind, namespace=namespace)
    svc_refs = []
    for svc in services:
        m = _meta(svc)
        if m["name"] and m["namespace"]:
            svc_refs.append((str(m["namespace"]), str(m["name"])))
    with_eps: set[Tuple[str, str]] = set()
    for ep in endpoints:
        m = _meta(ep)
        ns = str(m.get("namespace") or "")
        name = str(m.get("name") or "")
        if endpoint_kind == "Endpoints":
            with_eps.add((ns, name))
            continue
        labels = (ep.get("metadata") or {}).get("labels") or {}
        svc_name = str(labels.get("kubernetes.io/service-name") or "")
        if svc_name:
            with_eps.add((ns, svc_name))
            continue
        for svc_ns, svc in svc_refs:
            if svc_ns == ns and (name == svc or name.startswith(f"{svc}-")):
                with_eps.add((svc_ns, svc))
    missing = sorted([f"{ns}/{name}" for ns, name in svc_refs if (ns, name) not in with_eps])
    return {"count": len(missing), "services_without_endpoints": missing, "endpoint_kind": endpoint_kind}


def workload_not_ready_oracle(k8s: K8sClient, *, namespace: str = "*") -> Dict[str, Any]:
    by_kind: Dict[str, int] = {}
    total = 0
    for kind in ("Deployment", "StatefulSet", "DaemonSet"):
        try:
            items = _list(k8s, kind, namespace=namespace)
        except Exception:
            items = []
        not_ready = 0
        for obj in items:
            spec = obj.get("spec") or {}
            status = obj.get("status") or {}
            desired = int(spec.get("replicas") or 1) if kind in {"Deployment", "StatefulSet"} else int(status.get("desiredNumberScheduled") or 0)
            ready = int(status.get("readyReplicas") or status.get("numberReady") or 0)
            if ready < desired:
                not_ready += 1
        by_kind[kind] = not_ready
        total += not_ready
    return {"not_ready_total": total, "by_kind": by_kind}


def top_warning_events_oracle(k8s: K8sClient, *, namespace: str = "*", top_k: int = 10) -> Dict[str, Any]:
    events = _list(k8s, "Event", namespace=namespace)
    counts: Dict[str, int] = {}
    for ev in events:
        ev_type = str(ev.get("type") or "")
        if ev_type and ev_type.lower() != "warning":
            continue
        reason = str(ev.get("reason") or "Unknown")
        counts[reason] = counts.get(reason, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[: max(int(top_k), 1)]
    return {"reasons": [{"reason": k, "count": v} for k, v in ranked], "total_events": sum(counts.values())}


def image_pull_errors_oracle(k8s: K8sClient, *, namespace: str = "*") -> Dict[str, Any]:
    pods = _list(k8s, "Pod", namespace=namespace)
    failures = 0
    for pod in pods:
        status = pod.get("status") or {}
        reasons = [r.lower() for r in _pod_state_reasons(status)]
        if "imagepullbackoff" in reasons or "errimagepull" in reasons:
            failures += 1
    return {"count": failures}


def pvc_pending_oracle(k8s: K8sClient, *, namespace: str = "*") -> Dict[str, Any]:
    pvcs = _list(k8s, "PersistentVolumeClaim", namespace=namespace)
    pending = [p for p in pvcs if str((p.get("status") or {}).get("phase") or "") == "Pending"]
    return {"count": len(pending)}


def pv_binding_oracle(k8s: K8sClient) -> Dict[str, Any]:
    pvs = _list(k8s, "PersistentVolume", namespace="*")
    by_phase: Dict[str, int] = {}
    for pv in pvs:
        phase = str((pv.get("status") or {}).get("phase") or "Unknown")
        by_phase[phase] = by_phase.get(phase, 0) + 1
    return {"total": len(pvs), "by_phase": by_phase}


def node_conditions_oracle(k8s: K8sClient) -> Dict[str, Any]:
    nodes = _list(k8s, "Node", namespace="*")
    not_ready = 0
    for node in nodes:
        ready_ok = False
        for cond in list((node.get("status") or {}).get("conditions") or []):
            if str(cond.get("type")) == "Ready" and str(cond.get("status")) == "True":
                ready_ok = True
                break
        if not ready_ok:
            not_ready += 1
    return {"not_ready_count": not_ready}


def compute_truth(oracle_type: str, *, k8s: K8sClient, case: Dict[str, Any]) -> Dict[str, Any]:
    oracle = str(oracle_type or "").strip().lower()
    params = dict(case.get("oracle_params") or {})
    if oracle in {"none", "", "skip"}:
        return {"skip": True}
    if oracle == "inventory_count":
        kind_ref = str(params.get("kind_ref") or "Pod")
        namespace = str(params.get("namespace") or "*")
        return inventory_count_oracle(k8s, kind_ref=kind_ref, namespace=namespace)
    if oracle == "pods_bad_summary":
        return pods_bad_summary_oracle(k8s, namespace=str(params.get("namespace") or "*"))
    if oracle == "services_without_endpoints":
        return services_without_endpoints_oracle(k8s, namespace=str(params.get("namespace") or "*"))
    if oracle == "workload_not_ready":
        return workload_not_ready_oracle(k8s, namespace=str(params.get("namespace") or "*"))
    if oracle == "top_warning_events":
        return top_warning_events_oracle(
            k8s,
            namespace=str(params.get("namespace") or "*"),
            top_k=int(params.get("top_k") or 10),
        )
    if oracle == "image_pull_errors":
        return image_pull_errors_oracle(k8s, namespace=str(params.get("namespace") or "*"))
    if oracle == "pvc_pending":
        return pvc_pending_oracle(k8s, namespace=str(params.get("namespace") or "*"))
    if oracle == "pv_binding":
        return pv_binding_oracle(k8s)
    if oracle == "node_conditions":
        return node_conditions_oracle(k8s)
    return {"unsupported_oracle": oracle}


def compare_answer_to_truth(oracle_type: str, answer_data: Dict[str, Any], truth: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    oracle = str(oracle_type or "").strip().lower()
    if truth.get("skip"):
        return True, {}
    if truth.get("unsupported_oracle"):
        return True, {"note": f"unsupported oracle {truth.get('unsupported_oracle')}"}
    if not isinstance(answer_data, dict):
        return False, {"error": "answer_data_missing"}

    def _count(payload: Dict[str, Any], *keys: str) -> int:
        for key in keys:
            if key in payload:
                try:
                    return int(payload.get(key) or 0)
                except Exception:
                    return 0
        return 0

    if oracle == "inventory_count":
        got = _count(answer_data, "count")
        exp = _count(truth, "count")
        return got == exp, {"expected_count": exp, "actual_count": got}
    if oracle == "pods_bad_summary":
        got = _count(answer_data, "total_bad", "bad_total")
        exp = _count(truth, "total_bad")
        return got == exp, {"expected_total_bad": exp, "actual_total_bad": got}
    if oracle == "services_without_endpoints":
        got = _count(answer_data, "count")
        exp = _count(truth, "count")
        return got == exp, {"expected_count": exp, "actual_count": got}
    if oracle == "workload_not_ready":
        got = _count(answer_data, "not_ready_total")
        exp = _count(truth, "not_ready_total")
        return got == exp, {"expected_not_ready": exp, "actual_not_ready": got}
    if oracle == "top_warning_events":
        got = _count(answer_data, "total_events")
        exp = _count(truth, "total_events")
        return got == exp, {"expected_total_events": exp, "actual_total_events": got}
    if oracle == "image_pull_errors":
        got = _count(answer_data, "count")
        exp = _count(truth, "count")
        return got == exp, {"expected_count": exp, "actual_count": got}
    if oracle == "pvc_pending":
        got = _count(answer_data, "count")
        exp = _count(truth, "count")
        return got == exp, {"expected_count": exp, "actual_count": got}
    if oracle == "pv_binding":
        got = _count(answer_data, "total")
        exp = _count(truth, "total")
        return got == exp, {"expected_total": exp, "actual_total": got}
    if oracle == "node_conditions":
        got = _count(answer_data, "not_ready_count")
        exp = _count(truth, "not_ready_count")
        return got == exp, {"expected_not_ready_count": exp, "actual_not_ready_count": got}

    return True, {}

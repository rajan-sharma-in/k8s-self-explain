from __future__ import annotations

import json
import re
import time
import uuid
import copy
from typing import Any, Dict, List, Optional, Tuple

from kubernetes.client import ApiException
from pydantic import BaseModel, ConfigDict, Field

from .capabilities_report import build_capabilities_snapshot
from .capability_model import ClusterCapabilityModel
from .catalog import CatalogSnapshot
from .config import settings
from .errors import format_api_exception_text
from .k8s_client import K8sClient
from .memory.retrieve import memory_readiness, search_memory, timeline_memory
from .objective import Objective
from .planner import Plan, PlanStep, StepType, planner
from .reflect import ReflectionResult, reflect_round
from .resolver import ResolveStatus, resolve
from .trace import TraceRecorder


class GapItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    step_id: Optional[str] = None
    blocking: bool = False


class EvidenceBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    round_index: int
    ts: float
    cluster_context: str
    evidence_items: List[Dict[str, Any]] = Field(default_factory=list)
    existence_results: List[Dict[str, Any]] = Field(default_factory=list)
    gaps: List[Dict[str, Any]] = Field(default_factory=list)
    blocked: bool = False


class ObjectiveExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: Objective
    plans: List[Plan] = Field(default_factory=list)
    round_bundles: List[EvidenceBundle] = Field(default_factory=list)
    reflections: List[ReflectionResult] = Field(default_factory=list)
    blocked: bool = False

    @property
    def all_evidence(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for bundle in self.round_bundles:
            items.extend(bundle.evidence_items)
        return items

    @property
    def all_gaps(self) -> List[Dict[str, Any]]:
        gaps: List[Dict[str, Any]] = []
        for bundle in self.round_bundles:
            gaps.extend(bundle.gaps)
        return gaps

    @property
    def all_existence_results(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for bundle in self.round_bundles:
            out.extend(bundle.existence_results)
        return out


def _ev_id(prefix: str) -> str:
    return f"{prefix}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"


BLOCKING_GAP_CODES = {"RBAC_DENIED", "PERMISSION_DENIED", "LOGS_UNAVAILABLE"}


def _as_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        try:
            return obj.to_dict()
        except Exception:
            pass
    try:
        return obj.__dict__
    except Exception:
        return {"value": str(obj)}


def _meta(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        meta = obj.get("metadata") or {}
        return {
            "name": meta.get("name"),
            "namespace": meta.get("namespace"),
            "uid": meta.get("uid"),
            "kind": obj.get("kind"),
            "api_version": obj.get("apiVersion"),
        }
    meta = getattr(obj, "metadata", None)
    return {
        "name": getattr(meta, "name", None),
        "namespace": getattr(meta, "namespace", None),
        "uid": getattr(meta, "uid", None),
        "kind": getattr(obj, "kind", None),
        "api_version": getattr(obj, "api_version", None) or getattr(obj, "apiVersion", None),
    }


def _obj_status_text(obj: Any) -> str:
    payload = _as_dict(obj)
    status = payload.get("status")
    if status is None:
        status = getattr(obj, "status", None)
    return json.dumps(status, default=str, sort_keys=True)[:600] if status is not None else "status=<none>"


def _list_kind(
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    kind: str,
    namespace: Optional[str],
    *,
    label_selector: Optional[str] = None,
    field_selector: Optional[str] = None,
    limit: Optional[int] = None,
    trace: Optional[TraceRecorder] = None,
) -> List[Any]:
    canonical = capability_model.resolve_kind_aliases(kind) or kind
    ns = namespace if namespace is not None else "*"
    if hasattr(k8s, "list_any"):
        if trace:
            with trace.span("k8s_list_get"):
                return list(
                    k8s.list_any(
                        canonical,
                        namespace=ns,
                        label_selector=label_selector,
                        field_selector=field_selector,
                        limit=limit,
                    )
                )
        return list(
            k8s.list_any(
                canonical,
                namespace=ns,
                label_selector=label_selector,
                field_selector=field_selector,
                limit=limit,
            )
        )
    # Backward compatibility for tests using simplified fake clients.
    return list(k8s.list_kind(canonical, namespace=None if ns in ("*", None) else ns))


def _get_kind(
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    kind: str,
    name: str,
    namespace: Optional[str],
    trace: Optional[TraceRecorder] = None,
) -> Any:
    canonical = capability_model.resolve_kind_aliases(kind) or kind
    ns = namespace if namespace not in (None, "*") else None
    resource = capability_model.resource_for_kind(canonical)
    crd = capability_model.crd_for_kind(canonical)

    # Resolve namespace when omitted for namespaced resources.
    if ns is None:
        namespaced = bool(resource.namespaced) if resource else bool(crd and crd.scope.lower() == "namespaced")
        if namespaced:
            try:
                candidates = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    "*",
                    field_selector=f"metadata.name={name}",
                    limit=500,
                    trace=trace,
                )
            except ApiException as exc:
                if getattr(exc, "status", None) == 403:
                    raise
                candidates = _list_kind(k8s, capability_model, canonical, "*", limit=500, trace=trace)
            matching = [obj for obj in candidates if _meta(obj).get("name") == name]
            if len(matching) == 1:
                ns = _meta(matching[0]).get("namespace")
            elif len(matching) > 1:
                raise ValueError(f"Ambiguous resource name across namespaces: {canonical}/{name}")

    if hasattr(k8s, "get_any"):
        if trace:
            with trace.span("k8s_list_get"):
                return k8s.get_any(canonical, name=name, namespace=ns)
        return k8s.get_any(canonical, name=name, namespace=ns)
    # Backward compatibility for tests using simplified fake clients.
    return k8s.get_object(canonical, name, ns)


def _gap(code: str, message: str, step_id: str, *, blocking: bool = False) -> Dict[str, Any]:
    return GapItem(code=code, message=message, step_id=step_id, blocking=blocking).model_dump()


def _evidence(
    *,
    ev_type: str,
    subject: Dict[str, Any],
    content: str,
    source: str = "k8s_api",
    verify_commands: Optional[List[str]] = None,
    non_existence_statement: Optional[str] = None,
) -> Dict[str, Any]:
    row = {
        "evidence_id": _ev_id("ev"),
        "type": ev_type,
        "subject": subject,
        "ts": time.time(),
        "content": content,
        "source": source,
    }
    if verify_commands:
        row["verify_commands"] = verify_commands
    if non_existence_statement:
        row["non_existence_statement"] = non_existence_statement
    return row


def _pod_count_by_namespace_and_phase(items: List[Any]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for obj in items:
        m = _meta(obj)
        ns = m.get("namespace") or "<cluster>"
        if isinstance(obj, dict):
            phase = ((obj.get("status") or {}).get("phase") or "Unknown")
        else:
            phase = getattr(getattr(obj, "status", None), "phase", "Unknown")
        bucket = out.setdefault(ns, {})
        bucket[phase] = bucket.get(phase, 0) + 1
    return out


def _count_by_namespace(items: List[Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for obj in items:
        ns = _meta(obj).get("namespace") or "<cluster>"
        out[ns] = out.get(ns, 0) + 1
    return out


_BAD_POD_PHASES = {"pending", "failed", "unknown"}
_BAD_POD_REASONS = {
    "crashloopbackoff",
    "imagepullbackoff",
    "errimagepull",
    "oomkilled",
    "createcontainerconfigerror",
    "runcontainererror",
}


def _pod_status_payload(obj: Any) -> Dict[str, Any]:
    payload = _as_dict(obj)
    status = payload.get("status")
    if isinstance(status, dict):
        return status
    status_attr = getattr(obj, "status", None)
    if status_attr is None:
        return {}
    if isinstance(status_attr, dict):
        return status_attr
    return _as_dict(status_attr)


def _pod_ready_condition_is_false(status: Dict[str, Any]) -> bool:
    for cond in list(status.get("conditions") or []):
        cond_type = str(cond.get("type") or "").lower()
        cond_status = str(cond.get("status") or "").lower()
        if cond_type == "ready" and cond_status in {"false", "unknown"}:
            return True
    return False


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
            last_state = row.get("lastState") or {}
            last_waiting = last_state.get("waiting") or {}
            last_terminated = last_state.get("terminated") or {}
            if last_waiting.get("reason"):
                reasons.append(str(last_waiting.get("reason")))
            if last_terminated.get("reason"):
                reasons.append(str(last_terminated.get("reason")))
    return reasons


def _summarize_bad_pods(items: List[Any]) -> Dict[str, Any]:
    by_phase: Dict[str, int] = {}
    by_waiting_reason: Dict[str, int] = {}
    not_ready_count = 0
    bad_pods: List[str] = []

    for obj in items:
        meta = _meta(obj)
        status = _pod_status_payload(obj)
        phase = str(status.get("phase") or "Unknown")
        ready_false = _pod_ready_condition_is_false(status)
        reasons_raw = _pod_state_reasons(status)
        reasons_bad = [r for r in reasons_raw if r.strip().lower() in _BAD_POD_REASONS]
        is_bad = phase.lower() in _BAD_POD_PHASES or ready_false or bool(reasons_bad)
        if not is_bad:
            continue
        if ready_false:
            not_ready_count += 1
        by_phase[phase] = by_phase.get(phase, 0) + 1
        for reason in reasons_bad:
            by_waiting_reason[reason] = by_waiting_reason.get(reason, 0) + 1
        ns_name = str(meta.get("namespace") or "")
        pod_name = str(meta.get("name") or "")
        if pod_name:
            bad_pods.append(f"{ns_name}/{pod_name}" if ns_name else pod_name)

    return {
        "total_bad": len(bad_pods),
        "total_pods": len(items),
        "by_phase": dict(sorted(by_phase.items(), key=lambda kv: kv[0])),
        "by_waiting_reason": dict(sorted(by_waiting_reason.items(), key=lambda kv: kv[0])),
        "not_ready_count": int(not_ready_count),
        "pods": sorted(bad_pods)[:50],
        "definition": {
            "phase_any_of": sorted(_BAD_POD_PHASES),
            "ready_condition_false": True,
            "waiting_reason_any_of": sorted(_BAD_POD_REASONS),
        },
    }


def _status_dict(obj: Any) -> Dict[str, Any]:
    payload = _as_dict(obj)
    status = payload.get("status")
    return status if isinstance(status, dict) else {}


def _event_reason_message(ev: Any) -> tuple[str, str]:
    if isinstance(ev, dict):
        reason = str(ev.get("reason") or "?")
        message = str(ev.get("message") or "")
        return reason, message
    return str(getattr(ev, "reason", "?")), str(getattr(ev, "message", ""))


def _top_event_reasons_from_objects(events: List[Any], top_k: int = 10) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    examples: Dict[str, List[str]] = {}
    for ev in events:
        reason, message = _event_reason_message(ev)
        counts[reason] = counts.get(reason, 0) + 1
        bucket = examples.setdefault(reason, [])
        if message and len(bucket) < 3:
            bucket.append(message[:180])
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[: max(int(top_k), 1)]
    return {
        "reasons": [{"reason": reason, "count": count, "examples": examples.get(reason, [])} for reason, count in ranked],
        "total_events": len(events),
    }


def _node_conditions_summary(items: List[Any]) -> Dict[str, Any]:
    not_ready = []
    pressure_counts: Dict[str, int] = {"MemoryPressure": 0, "DiskPressure": 0, "PIDPressure": 0}
    for obj in items:
        meta = _meta(obj)
        status = _status_dict(obj)
        conditions = list(status.get("conditions") or [])
        ready_ok = False
        for cond in conditions:
            ctype = str(cond.get("type") or "")
            cstatus = str(cond.get("status") or "")
            if ctype == "Ready":
                ready_ok = cstatus == "True"
            if ctype in pressure_counts and cstatus == "True":
                pressure_counts[ctype] = pressure_counts.get(ctype, 0) + 1
        if not ready_ok and meta.get("name"):
            not_ready.append(str(meta.get("name")))
    return {"not_ready_nodes": sorted(not_ready), "not_ready_count": len(not_ready), "pressure_counts": pressure_counts}


def _workload_readiness_summary(items: List[Any], kind: str) -> Dict[str, Any]:
    examples: List[str] = []
    not_ready = 0
    for obj in items:
        meta = _meta(obj)
        name = str(meta.get("name") or "")
        ns = str(meta.get("namespace") or "")
        status = _status_dict(obj)
        spec = _as_dict(obj).get("spec") or {}
        desired = int(spec.get("replicas") or 1) if kind.lower() in {"deployment", "statefulset"} else int(status.get("desiredNumberScheduled") or 0)
        ready = int(status.get("readyReplicas") or status.get("numberReady") or 0)
        if ready < desired:
            not_ready += 1
            if name and len(examples) < 20:
                examples.append(f"{ns}/{name}" if ns else name)
    return {"kind": kind, "not_ready_total": not_ready, "examples": sorted(examples)}


def _job_failure_summary(items: List[Any], kind: str) -> Dict[str, Any]:
    failed = 0
    active = 0
    examples: List[str] = []
    for obj in items:
        meta = _meta(obj)
        name = str(meta.get("name") or "")
        ns = str(meta.get("namespace") or "")
        status = _status_dict(obj)
        if int(status.get("failed") or 0) > 0:
            failed += 1
            if name and len(examples) < 20:
                examples.append(f"{ns}/{name}" if ns else name)
        if int(status.get("active") or 0) > 0:
            active += 1
    return {"kind": kind, "failed_total": failed, "active_total": active, "examples": sorted(examples)}


def _hpa_status_summary(items: List[Any]) -> Dict[str, Any]:
    total = len(items)
    limited = 0
    missing_metrics = 0
    examples: List[str] = []
    for obj in items:
        meta = _meta(obj)
        status = _status_dict(obj)
        conditions = list(status.get("conditions") or [])
        for cond in conditions:
            ctype = str(cond.get("type") or "")
            cstatus = str(cond.get("status") or "")
            if ctype == "ScalingLimited" and cstatus == "True":
                limited += 1
            if ctype == "AbleToScale" and cstatus != "True":
                missing_metrics += 1
        name = str(meta.get("name") or "")
        ns = str(meta.get("namespace") or "")
        if name and len(examples) < 20:
            examples.append(f"{ns}/{name}" if ns else name)
    return {"total_hpas": total, "scaling_limited": limited, "missing_metrics": missing_metrics, "examples": sorted(examples)}


def _service_endpoints_map(services: List[Any], endpoints: List[Any], endpoint_kind: str) -> Dict[str, Any]:
    service_keys = []
    for svc in services:
        meta = _meta(svc)
        if meta.get("name") and meta.get("namespace"):
            service_keys.append((str(meta.get("namespace")), str(meta.get("name"))))
    ep_pairs: set[tuple[str, str]] = set()
    for ep in endpoints:
        meta = _meta(ep)
        ep_ns = str(meta.get("namespace") or "")
        ep_name = str(meta.get("name") or "")
        if endpoint_kind.lower() == "endpoints":
            ep_pairs.add((ep_ns, ep_name))
        else:
            for svc_ns, svc_name in service_keys:
                if svc_ns == ep_ns and (ep_name == svc_name or ep_name.startswith(f"{svc_name}-")):
                    ep_pairs.add((svc_ns, svc_name))
    without = sorted([f"{ns}/{name}" for ns, name in service_keys if (ns, name) not in ep_pairs])
    with_count = len(service_keys) - len(without)
    return {"count": len(without), "services_without_endpoints": without, "services_with_endpoints": with_count}


def _lb_pending_summary(services: List[Any]) -> Dict[str, Any]:
    pending: List[str] = []
    for svc in services:
        payload = _as_dict(svc)
        meta = _meta(svc)
        spec = payload.get("spec") or {}
        if str(spec.get("type") or "") != "LoadBalancer":
            continue
        ingress = (((payload.get("status") or {}).get("loadBalancer") or {}).get("ingress") or [])
        if not ingress and meta.get("name"):
            ns = str(meta.get("namespace") or "")
            pending.append(f"{ns}/{meta.get('name')}" if ns else str(meta.get("name")))
    return {"pending_lbs": sorted(pending), "count": len(pending)}


def _pvc_pending_summary(items: List[Any]) -> Dict[str, Any]:
    pending: List[str] = []
    by_storage_class: Dict[str, int] = {}
    for pvc in items:
        payload = _as_dict(pvc)
        meta = _meta(pvc)
        status = payload.get("status") or {}
        phase = str(status.get("phase") or "")
        if phase == "Pending":
            ns = str(meta.get("namespace") or "")
            name = str(meta.get("name") or "")
            if name:
                pending.append(f"{ns}/{name}" if ns else name)
            sc = str(((payload.get("spec") or {}).get("storageClassName")) or "<none>")
            by_storage_class[sc] = by_storage_class.get(sc, 0) + 1
    return {"pending_pvcs": sorted(pending), "count": len(pending), "by_storage_class": by_storage_class}


def _pv_binding_summary(items: List[Any]) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for pv in items:
        phase = str((_as_dict(pv).get("status") or {}).get("phase") or "Unknown")
        counts[phase] = counts.get(phase, 0) + 1
    return {"by_phase": counts, "total": len(items)}


def _image_pull_error_summary(items: List[Any]) -> Dict[str, Any]:
    failures: List[Dict[str, str]] = []
    for pod in items:
        meta = _meta(pod)
        status = _status_dict(pod)
        reasons = _pod_state_reasons(status)
        for reason in reasons:
            lower = reason.lower()
            if lower in {"imagepullbackoff", "errimagepull"}:
                failures.append(
                    {
                        "namespace": str(meta.get("namespace") or ""),
                        "name": str(meta.get("name") or ""),
                        "reason": reason,
                    }
                )
                break
    return {"count": len(failures), "image_pull_failures": failures[:50]}


def _group_memory_hits(hits: List[Dict[str, Any]], op: str) -> Dict[str, Any]:
    texts = [str(row.get("content") or "") for row in hits]
    if op == "CHANGE_SUMMARY":
        return {"top_changes": texts[:20], "count": len(texts)}
    if op == "ROOT_CAUSE_PATTERNS":
        patterns: Dict[str, int] = {}
        for text in texts:
            t = text.lower()
            key = "Other"
            if "crashloopbackoff" in t:
                key = "CrashLoopBackOff"
            elif "imagepullbackoff" in t or "errimagepull" in t:
                key = "ImagePullBackOff"
            elif "oomkilled" in t:
                key = "OOMKilled"
            elif "failedscheduling" in t:
                key = "FailedScheduling"
            patterns[key] = patterns.get(key, 0) + 1
        return {"patterns": [{"name": k, "count": v} for k, v in sorted(patterns.items(), key=lambda kv: kv[1], reverse=True)]}
    if op == "SIMILARITY_CLUSTER":
        buckets: Dict[str, int] = {}
        for text in texts:
            token = text.split("snippet=", 1)[-1][:40] if "snippet=" in text else text[:40]
            buckets[token] = buckets.get(token, 0) + 1
        return {"clusters": [{"label": k, "count": v} for k, v in sorted(buckets.items(), key=lambda kv: kv[1], reverse=True)[:10]]}
    return {"matches": texts[:20], "count": len(texts)}


def _events_from_prior(prior: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for ev in prior:
        if ev.get("type") != "event":
            continue
        content = str(ev.get("content") or "")
        reason, message = "Unknown", content
        if ":" in content:
            lhs, rhs = content.split(":", 1)
            reason = lhs.strip() or "Unknown"
            message = rhs.strip()
        rows.append({"reason": reason, "message": message})
    return rows


def _memory_hits_from_prior(prior: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for ev in prior:
        if ev.get("type") != "memory_hit":
            continue
        out.append({"content": str(ev.get("content") or "")})
    return out


def _timeline_from_prior(prior: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = [ev for ev in prior if ev.get("type") == "memory_timeline"]
    if not rows:
        return []
    payload = str(rows[-1].get("content") or "[]")
    try:
        data = json.loads(payload)
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _kubectl_get_scope_arg(kind: str, ns_scope: Optional[str], capability_model: ClusterCapabilityModel) -> str:
    canonical = capability_model.resolve_kind_aliases(kind) or kind
    resource = capability_model.resource_for_kind(canonical)
    if resource is not None and not resource.namespaced:
        return ""
    if ns_scope in (None, "*"):
        return "-A"
    return f"-n {ns_scope}"


def _parse_log_diagnosis(raw_input: str) -> Dict[str, Any]:
    text = str(raw_input or "")
    lowered = text.lower()
    diagnosis = {
        "class": "Unknown",
        "confidence": 0.3,
        "extracted_entities": {"kind": None, "namespace": None, "name": None},
        "key_lines": [],
    }
    patterns = [
        ("CrashLoopBackOff", r"crashloopbackoff|back[- ]off restarting failed container", 0.95),
        ("ImagePullBackOff", r"imagepullbackoff|errimagepull|pull access denied", 0.95),
        ("OOMKilled", r"oomkilled|out of memory|oom", 0.9),
        ("ProbeFailed", r"liveness probe failed|readiness probe failed|probe failed", 0.85),
        ("FailedScheduling", r"failedscheduling|insufficient (memory|cpu)|untolerated taint|no nodes are available", 0.92),
        ("RBACDenied", r"forbidden|cannot .* resource|rbac", 0.9),
        ("DNSOrNetwork", r"no such host|connection refused|i/o timeout|tls handshake timeout|network", 0.75),
    ]
    chosen = None
    for klass, pat, conf in patterns:
        if re.search(pat, lowered):
            chosen = (klass, conf, pat)
            break
    if chosen:
        diagnosis["class"] = chosen[0]
        diagnosis["confidence"] = chosen[1]
        token_re = re.compile(chosen[2], re.IGNORECASE)
    else:
        token_re = re.compile(r"error|failed|exception", re.IGNORECASE)

    pod_match = re.search(r"\bpod[/\s:]([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b", lowered)
    ns_match = re.search(r"\b(?:namespace|ns)[/\s:=]+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b", lowered)
    if pod_match:
        diagnosis["extracted_entities"]["kind"] = "Pod"
        diagnosis["extracted_entities"]["name"] = pod_match.group(1)
    if ns_match:
        diagnosis["extracted_entities"]["namespace"] = ns_match.group(1)

    key_lines: List[str] = []
    for line in text.splitlines():
        tok = line.strip()
        if not tok:
            continue
        if token_re.search(tok):
            key_lines.append(tok[:220])
            if len(key_lines) >= 6:
                break
    diagnosis["key_lines"] = key_lines
    return diagnosis


def _execute_step(
    step: PlanStep,
    objective: Objective,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    prior_evidence: Optional[List[Dict[str, Any]]] = None,
    trace: Optional[TraceRecorder] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], bool]:
    evs: List[Dict[str, Any]] = []
    existence: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    stop = False

    inputs = step.inputs or {}
    kind = str(inputs.get("kind") or (objective.target_kinds[0] if objective.target_kinds else "Pod"))
    if "namespace" in inputs:
        ns = inputs.get("namespace")
    elif objective.scope.namespace is not None:
        ns = objective.scope.namespace
    else:
        ns = None
    name = inputs.get("name") or objective.scope.name

    prior = list(prior_evidence or [])

    try:
        if step.step_type == StepType.CAP_CHECK:
            supported = capability_model.is_kind_supported(kind)
            evs.append(
                _evidence(
                    ev_type="capability_check",
                    subject={"kind": kind, "namespace": None, "name": None},
                    content=f"kind={kind} supported={supported}",
                    source="discovery",
                )
            )
            if not supported:
                statement = f"{kind} kind not present in API resources"
                evs.append(
                    _evidence(
                        ev_type="non_existence",
                        subject={"kind": kind, "namespace": None, "name": name},
                        content=statement,
                        source="discovery",
                        non_existence_statement=statement,
                    )
                )
                existence.append({"kind": kind, "name": name, "namespace": ns, "exists": False})
                gaps.append(_gap("KIND_NOT_SUPPORTED", statement, step.step_id))
                stop = True

        elif step.step_type == StepType.RESOLVE:
            if not name:
                gaps.append(_gap("MISSING_INPUT", "RESOLVE step requires object name", step.step_id))
            else:
                if trace:
                    with trace.span("resolve"):
                        resolved = resolve(
                            k8s=k8s,
                            capability_model=capability_model,
                            kind_ref=kind,
                            name=name,
                            namespace=ns,
                        )
                else:
                    resolved = resolve(
                        k8s=k8s,
                        capability_model=capability_model,
                        kind_ref=kind,
                        name=name,
                        namespace=ns,
                    )
                evs.append(
                    _evidence(
                        ev_type="resolve_result",
                        subject={"kind": resolved.kind, "name": resolved.name, "namespace": resolved.namespace},
                        content=resolved.message,
                    )
                )
                if resolved.status == ResolveStatus.RESOLVED:
                    existence.append({"kind": resolved.kind, "name": resolved.name, "namespace": resolved.namespace, "exists": True})
                elif resolved.status == ResolveStatus.NOT_FOUND:
                    statement = f"{resolved.kind} {resolved.name} not found"
                    evs.append(
                        _evidence(
                            ev_type="non_existence",
                            subject={"kind": resolved.kind, "name": resolved.name, "namespace": ns or "*"},
                            content=statement,
                            non_existence_statement=statement,
                        )
                    )
                    existence.append({"kind": resolved.kind, "name": resolved.name, "namespace": ns or "*", "exists": False})
                    gaps.append(_gap("NOT_FOUND", resolved.message, step.step_id))
                    stop = True
                elif resolved.status == ResolveStatus.AMBIGUOUS:
                    candidates_txt = ", ".join(f"{c.namespace}/{c.name}" for c in resolved.candidates)
                    gaps.append(_gap("AMBIGUOUS_NAME", f"{resolved.message}: {candidates_txt}", step.step_id))
                    stop = True
                else:
                    gaps.append(_gap("RESOLVE_ERROR", resolved.message, step.step_id))
                    stop = True

        elif step.step_type == StepType.LIST:
            canonical = capability_model.resolve_kind_aliases(kind) or kind
            ns_scope = ns if ns is not None else "*"
            items = _list_kind(
                k8s,
                capability_model,
                canonical,
                ns_scope,
                label_selector=inputs.get("label_selector"),
                field_selector=inputs.get("field_selector"),
                limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                trace=trace,
            )
            limit = int(inputs.get("limit", len(items)))
            listed = items[: max(limit, 0)]
            for obj in listed:
                m = _meta(obj)
                evs.append(
                    _evidence(
                        ev_type=f"{canonical.lower()}_list",
                        subject={"kind": canonical, "name": m.get("name"), "namespace": m.get("namespace")},
                        content="listed",
                    )
                )

            if canonical.lower() == "pod" and inputs.get("groupby") == "namespace":
                grouped = _pod_count_by_namespace_and_phase(items)
                evs.append(
                    _evidence(
                        ev_type="pod_count_by_namespace_phase",
                        subject={"kind": "Pod", "name": "*", "namespace": ns_scope},
                        content=json.dumps(grouped, sort_keys=True),
                        verify_commands=["kubectl get pods -A --no-headers"],
                    )
                )

            evs.append(
                _evidence(
                    ev_type="list_summary",
                    subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                    content=f"{canonical} count={len(items)} scope_ns={ns_scope}",
                    verify_commands=[f"kubectl get {canonical.lower()} {_kubectl_get_scope_arg(canonical, ns_scope, capability_model)}".strip()],
                )
            )
            if not items:
                statement = f"No {canonical} resources found in scope {ns_scope}"
                evs.append(
                    _evidence(
                        ev_type="non_existence",
                        subject={"kind": canonical, "name": name, "namespace": ns_scope},
                        content=statement,
                        non_existence_statement=statement,
                    )
                )
                existence.append({"kind": canonical, "name": name, "namespace": ns_scope, "exists": False})

        elif step.step_type == StepType.GET:
            if not name:
                gaps.append(_gap("MISSING_INPUT", "GET step requires object name", step.step_id))
            else:
                canonical = capability_model.resolve_kind_aliases(kind) or kind
                obj = _get_kind(k8s, capability_model, canonical, name, ns, trace=trace)
                m = _meta(obj)
                existence.append({"kind": canonical, "name": m.get("name"), "namespace": m.get("namespace"), "exists": True})
                status_text = _obj_status_text(obj)
                evs.extend(
                    [
                        _evidence(
                            ev_type="resource_get",
                            subject={"kind": canonical, "name": m.get("name"), "namespace": m.get("namespace")},
                            content=f"fetched {canonical} {m.get('name')}",
                        ),
                        _evidence(
                            ev_type=f"{canonical.lower()}_status",
                            subject={"kind": canonical, "name": m.get("name"), "namespace": m.get("namespace")},
                            content=status_text,
                        ),
                    ]
                )

        elif step.step_type == StepType.EVENTS:
            if name:
                obj = _get_kind(k8s, capability_model, kind, name, ns, trace=trace)
                uid = _meta(obj).get("uid")
                if not uid:
                    gaps.append(_gap("MISSING_UID", "Object UID unavailable for event query", step.step_id))
                else:
                    if trace:
                        with trace.span("k8s_events"):
                            events = k8s.get_events_for_uid(
                                uid=uid,
                                namespace=None if ns in (None, "*") else ns,
                                limit=int(inputs.get("limit", 20)),
                            )
                    else:
                        events = k8s.get_events_for_uid(
                            uid=uid,
                            namespace=None if ns in (None, "*") else ns,
                            limit=int(inputs.get("limit", 20)),
                        )
                    for ev in events:
                        involved = getattr(ev, "involved_object", None)
                        evs.append(
                            _evidence(
                                ev_type="event",
                                subject={
                                    "kind": getattr(involved, "kind", kind),
                                    "name": getattr(involved, "name", name),
                                    "namespace": getattr(getattr(ev, "metadata", None), "namespace", ns),
                                },
                                content=f"{getattr(ev, 'reason', '?')}: {getattr(ev, 'message', '')}",
                                verify_commands=[f"kubectl get events {'-A' if ns in (None, '*') else f'-n {ns}'} --sort-by=.metadata.creationTimestamp"],
                            )
                        )
            else:
                all_events = _list_kind(k8s, capability_model, "Event", ns if ns is not None else "*", trace=trace)
                for ev in all_events[-int(inputs.get("limit", 20)):]:
                    evs.append(
                        _evidence(
                            ev_type="event",
                            subject={"kind": "Event", "name": _meta(ev).get("name"), "namespace": _meta(ev).get("namespace")},
                            content=f"{getattr(ev, 'reason', '?')}: {getattr(ev, 'message', '')}",
                        )
                    )

        elif step.step_type == StepType.LOGS:
            if not name:
                gaps.append(_gap("MISSING_INPUT", "LOGS step requires object name", step.step_id))
            else:
                canonical = capability_model.resolve_kind_aliases(kind) or kind
                if canonical.lower() != "pod":
                    gaps.append(_gap("UNSUPPORTED_LOG_KIND", f"LOGS currently supports Pod, got {canonical}", step.step_id))
                else:
                    log_ns = None if ns in (None, "*") else ns
                    if log_ns is None:
                        pods = _list_kind(
                            k8s,
                            capability_model,
                            "Pod",
                            "*",
                            field_selector=f"metadata.name={name}",
                            limit=500,
                            trace=trace,
                        )
                        matches = [p for p in pods if _meta(p).get("name") == name]
                        if len(matches) == 1:
                            log_ns = _meta(matches[0]).get("namespace")
                        elif not matches:
                            gaps.append(_gap("NOT_FOUND", f"Pod {name} not found", step.step_id))
                        else:
                            gaps.append(_gap("AMBIGUOUS_NAME", f"Pod {name} exists in multiple namespaces; specify namespace", step.step_id))
                    if log_ns is None:
                        gaps.append(_gap("LOGS_UNAVAILABLE", "Pod namespace required to fetch logs", step.step_id, blocking=True))
                        return evs, existence, gaps, True
                    if trace:
                        with trace.span("k8s_logs"):
                            text = k8s.get_pod_logs_tail(
                                namespace=log_ns,
                                pod=name,
                                container=inputs.get("container"),
                                lines=int(inputs.get("lines", 100)),
                            )
                    else:
                        text = k8s.get_pod_logs_tail(
                            namespace=log_ns,
                            pod=name,
                            container=inputs.get("container"),
                            lines=int(inputs.get("lines", 100)),
                        )
                    evs.append(
                        _evidence(
                            ev_type="pod_logs",
                            subject={"kind": "Pod", "name": name, "namespace": log_ns},
                            content=(text or "")[-1000:],
                            verify_commands=[f"kubectl logs {name} -n {log_ns} --tail={int(inputs.get('lines', 100))}"],
                        )
                    )

        elif step.step_type == StepType.OWNER_CHAIN:
            if not name:
                gaps.append(_gap("MISSING_INPUT", "OWNER_CHAIN step requires object name", step.step_id))
            else:
                canonical = capability_model.resolve_kind_aliases(kind) or kind
                max_depth = int(inputs.get("max_depth", 4))
                current_kind = canonical
                current_name = name
                current_ns = None if ns == "*" else ns
                depth = 0
                while depth < max_depth:
                    obj = _get_kind(k8s, capability_model, current_kind, current_name, current_ns, trace=trace)
                    meta = _meta(obj)
                    owner_refs = []
                    if isinstance(obj, dict):
                        owner_refs = (obj.get("metadata") or {}).get("ownerReferences") or []
                    else:
                        owner_refs = getattr(getattr(obj, "metadata", None), "owner_references", None) or []
                    if not owner_refs:
                        break
                    owner = owner_refs[0]
                    owner_kind = owner.get("kind") if isinstance(owner, dict) else getattr(owner, "kind", None)
                    owner_name = owner.get("name") if isinstance(owner, dict) else getattr(owner, "name", None)
                    if not owner_kind or not owner_name:
                        break
                    evs.append(
                        _evidence(
                            ev_type="owner_chain",
                            subject={"kind": meta.get("kind") or current_kind, "name": current_name, "namespace": meta.get("namespace")},
                            content=f"owner -> {owner_kind}/{owner_name}",
                        )
                    )
                    current_kind = owner_kind
                    current_name = owner_name
                    depth += 1

        elif step.step_type == StepType.RELATED:
            if not name:
                # generic related summary path
                evs.append(
                    _evidence(
                        ev_type="related_summary",
                        subject={"kind": kind, "name": None, "namespace": ns},
                        content="No explicit object name; related resources summarized from list evidence.",
                    )
                )
            else:
                canonical = capability_model.resolve_kind_aliases(kind) or kind
                ns_eff = None if ns in (None, "*") else ns
                if canonical.lower() == "pod":
                    pod = _get_kind(k8s, capability_model, canonical, name, ns_eff, trace=trace)
                    labels = {}
                    if isinstance(pod, dict):
                        labels = (pod.get("metadata") or {}).get("labels") or {}
                    else:
                        labels = getattr(getattr(pod, "metadata", None), "labels", None) or {}
                    services = _list_kind(k8s, capability_model, "Service", ns_eff, trace=trace)
                    for svc in services:
                        selector = {}
                        if isinstance(svc, dict):
                            selector = (svc.get("spec") or {}).get("selector") or {}
                        else:
                            selector = getattr(getattr(svc, "spec", None), "selector", None) or {}
                        if selector and all(labels.get(k) == v for k, v in selector.items()):
                            sm = _meta(svc)
                            evs.append(
                                _evidence(
                                    ev_type="related_resource",
                                    subject={"kind": "Service", "name": sm.get("name"), "namespace": sm.get("namespace")},
                                    content=f"Service {sm.get('name')} selects Pod {name}",
                                )
                            )
                else:
                    evs.append(
                        _evidence(
                            ev_type="related_resource",
                            subject={"kind": canonical, "name": name, "namespace": ns},
                            content=f"Related-resource lookup for {canonical}/{name} executed.",
                        )
                    )

        elif step.step_type == StepType.DIFF:
            if bool(inputs.get("from_memory_timeline")):
                timeline_rows = [ev for ev in prior if ev.get("type") == "memory_timeline"]
                latest = timeline_rows[-1] if timeline_rows else None
                entries = []
                if latest:
                    try:
                        entries = json.loads(str(latest.get("content") or "[]"))
                    except Exception:
                        entries = []
                if len(entries) < 2:
                    gaps.append(_gap("INSUFFICIENT_HISTORY", "Need at least two memory snapshots to diff", step.step_id))
                else:
                    newer = entries[0]
                    older = entries[1]
                    changed = str(newer.get("fingerprint")) != str(older.get("fingerprint"))
                    evs.append(
                        _evidence(
                            ev_type="diff_result",
                            subject={
                                "kind": inputs.get("kind") or kind,
                                "name": inputs.get("name") or name,
                                "namespace": inputs.get("namespace") or ns,
                            },
                            content=(
                                f"memory snapshot changed between {older.get('ts')} and {newer.get('ts')}"
                                if changed
                                else "memory snapshots are identical"
                            ),
                            source="semantic_memory",
                        )
                    )
                return evs, existence, gaps, False
            canonical = capability_model.resolve_kind_aliases(kind) or kind
            left_name = inputs.get("left_name")
            right_name = inputs.get("right_name")
            if not left_name or not right_name:
                gaps.append(_gap("MISSING_INPUT", "DIFF step requires left_name and right_name", step.step_id))
            else:
                left = _get_kind(k8s, capability_model, canonical, str(left_name), ns, trace=trace)
                right = _get_kind(k8s, capability_model, canonical, str(right_name), ns, trace=trace)
                left_dict = _as_dict(left)
                right_dict = _as_dict(right)
                l_spec = json.dumps(left_dict.get("spec"), sort_keys=True, default=str)
                r_spec = json.dumps(right_dict.get("spec"), sort_keys=True, default=str)
                changed = l_spec != r_spec
                evs.append(
                    _evidence(
                        ev_type="diff_result",
                        subject={"kind": canonical, "name": f"{left_name} vs {right_name}", "namespace": ns},
                        content="spec differs" if changed else "spec is identical",
                        verify_commands=[
                            f"kubectl get {canonical.lower()} {left_name} {'-A' if ns in (None, '*') else f'-n {ns}'} -o yaml",
                            f"kubectl get {canonical.lower()} {right_name} {'-A' if ns in (None, '*') else f'-n {ns}'} -o yaml",
                        ],
                    )
                )

        elif step.step_type == StepType.CAPABILITIES:
            if trace:
                with trace.span("capabilities_snapshot"):
                    snapshot = build_capabilities_snapshot(k8s=k8s, capability_model=capability_model)
            else:
                snapshot = build_capabilities_snapshot(k8s=k8s, capability_model=capability_model)
            evs.append(
                _evidence(
                    ev_type="coverage_report",
                    subject={"kind": "Cluster", "name": k8s.context.name, "namespace": None},
                    content=json.dumps(snapshot.get("coverage_report"), sort_keys=True),
                    source="capabilities",
                )
            )
            evs.append(
                _evidence(
                    ev_type="prerequisites_report",
                    subject={"kind": "Cluster", "name": k8s.context.name, "namespace": None},
                    content=json.dumps(snapshot.get("prerequisites"), sort_keys=True),
                    source="capabilities",
                )
            )

        elif step.step_type == StepType.MEMORY_CHECK:
            status = memory_readiness(trace=trace)
            payload = status.model_dump()
            evs.append(
                _evidence(
                    ev_type="memory_status",
                    subject={"kind": "Memory", "name": "semantic", "namespace": None},
                    content=json.dumps(payload, sort_keys=True),
                    source="semantic_memory",
                    verify_commands=["curl -s http://localhost:7007/capabilities | jq '.memory_status'"],
                )
            )
            if not status.ready:
                gaps.append(
                    _gap(
                        "MEMORY_NOT_READY",
                        status.error or "semantic memory not ready",
                        step.step_id,
                    )
                )
                stop = True

        elif step.step_type == StepType.MEMORY_SEARCH:
            query_text = str(inputs.get("query_text") or objective.question or "").strip()
            filters = inputs.get("filters") if isinstance(inputs.get("filters"), dict) else {}
            if not query_text:
                gaps.append(_gap("MISSING_INPUT", "MEMORY_SEARCH requires query_text", step.step_id))
            else:
                hits, status = search_memory(
                    query_text=query_text,
                    filters=filters,
                    time_window=inputs.get("time_window"),
                    top_k=int(inputs.get("top_k") or settings.memory_top_k),
                    trace=trace,
                )
                if not status.ready:
                    gaps.append(_gap("MEMORY_NOT_READY", status.error or "semantic memory unavailable", step.step_id))
                    stop = True
                elif not hits:
                    evs.append(
                        _evidence(
                            ev_type="non_existence",
                            subject={"kind": "Memory", "name": None, "namespace": None},
                            content="No semantic memory hits found for query.",
                            source="semantic_memory",
                            non_existence_statement="No semantic memory hits found for query.",
                        )
                    )
                for hit in hits:
                    evs.append(
                        _evidence(
                            ev_type="memory_hit",
                            subject={"kind": hit.kind, "name": hit.name, "namespace": hit.namespace},
                            content=f"score={hit.score:.3f} ts={hit.ts} snippet={hit.text[:260]}",
                            source="semantic_memory",
                        )
                    )

        elif step.step_type == StepType.MEMORY_TIMELINE:
            timeline_kind = str(inputs.get("kind") or kind)
            timeline_name = str(inputs.get("name") or name or "").strip()
            timeline_ns = inputs.get("namespace")
            if timeline_ns in ("*", ""):
                timeline_ns = None
            if not timeline_name:
                gaps.append(_gap("MISSING_INPUT", "MEMORY_TIMELINE requires resource name", step.step_id))
            else:
                hits, status = timeline_memory(
                    kind=timeline_kind,
                    namespace=timeline_ns,
                    name=timeline_name,
                    time_window=inputs.get("time_window"),
                    last_n=int(inputs.get("last_n") or 2),
                    trace=trace,
                )
                if not status.ready:
                    gaps.append(_gap("MEMORY_NOT_READY", status.error or "semantic memory unavailable", step.step_id))
                    stop = True
                elif not hits:
                    gaps.append(
                        _gap(
                            "INSUFFICIENT_HISTORY",
                            f"No historical snapshots found for {timeline_kind}/{timeline_name}",
                            step.step_id,
                        )
                    )
                else:
                    timeline_payload = [
                        {
                            "doc_id": h.doc_id,
                            "ts": h.ts,
                            "fingerprint": h.payload.get("fingerprint"),
                            "kind": h.kind,
                            "namespace": h.namespace,
                            "name": h.name,
                            "text": h.text[:300],
                        }
                        for h in hits
                    ]
                    evs.append(
                        _evidence(
                            ev_type="memory_timeline",
                            subject={"kind": timeline_kind, "name": timeline_name, "namespace": timeline_ns},
                            content=json.dumps(timeline_payload, sort_keys=True),
                            source="semantic_memory",
                        )
                    )
                    for h in hits:
                        evs.append(
                            _evidence(
                                ev_type="memory_hit",
                                subject={"kind": h.kind, "name": h.name, "namespace": h.namespace},
                                content=f"timeline ts={h.ts} snippet={h.text[:220]}",
                                source="semantic_memory",
                            )
                        )

        elif step.step_type == StepType.LOG_PARSE:
            raw_input = str(inputs.get("raw_input") or objective.question or "").strip()
            if not raw_input:
                gaps.append(_gap("MISSING_INPUT", "LOG_PARSE requires raw_input", step.step_id))
            else:
                diagnosis = _parse_log_diagnosis(raw_input)
                entities = diagnosis.get("extracted_entities") or {}
                evs.append(
                    _evidence(
                        ev_type="log_diagnosis",
                        subject={
                            "kind": entities.get("kind") or kind,
                            "name": entities.get("name") or name,
                            "namespace": entities.get("namespace") or ns,
                        },
                        content=json.dumps(diagnosis, sort_keys=True),
                        source="log_parser",
                    )
                )
                if not entities.get("name"):
                    gaps.append(
                        _gap(
                            "MISSING_INPUT",
                            "Could not infer pod/resource name from logs. Provide pod name/namespace for live validation.",
                            step.step_id,
                        )
                    )

        elif step.step_type == StepType.AGGREGATE:
            operation = str(inputs.get("operation") or "").upper()
            if operation == "SET_DIFF":
                namespaces = _list_kind(k8s, capability_model, "Namespace", "*", trace=trace)
                pods = _list_kind(k8s, capability_model, "Pod", "*", trace=trace)
                all_ns = sorted(
                    {
                        str((obj.get("metadata") or {}).get("name"))
                        for obj in namespaces
                        if isinstance(obj, dict) and (obj.get("metadata") or {}).get("name")
                    }
                )
                ns_with_pods = sorted(
                    {
                        str((obj.get("metadata") or {}).get("namespace"))
                        for obj in pods
                        if isinstance(obj, dict) and (obj.get("metadata") or {}).get("namespace")
                    }
                )
                missing = sorted(set(all_ns) - set(ns_with_pods))
                evs.append(
                    _evidence(
                        ev_type="namespaces_without_pods",
                        subject={"kind": "Namespace", "name": "*", "namespace": "*"},
                        content=json.dumps({"count": len(missing), "namespaces": missing}, sort_keys=True),
                        verify_commands=["kubectl get ns", "kubectl get pods -A"],
                    )
                )
            elif operation == "NODE_CONDITIONS_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or "Node") or "Node"
                ns_scope = "*"
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                summary = _node_conditions_summary(items)
                evs.append(
                    _evidence(
                        ev_type="node_conditions_summary",
                        subject={"kind": canonical, "name": "*", "namespace": "*"},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=["kubectl get nodes", "kubectl describe nodes"],
                    )
                )
            elif operation == "TOP_EVENT_REASONS":
                top_k = int(inputs.get("top_k") or 10)
                events = _events_from_prior(prior)
                summary = _top_event_reasons_from_objects(events, top_k=top_k)
                evs.append(
                    _evidence(
                        ev_type="top_event_reasons",
                        subject={"kind": "Event", "name": "*", "namespace": ns or "*"},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=[f"kubectl get events {_kubectl_get_scope_arg('Event', ns or '*', capability_model)}"],
                    )
                )
            elif operation == "JOIN_SERVICE_ENDPOINTS":
                endpoint_kind = str(inputs.get("endpoint_kind") or "EndpointSlice")
                services = _list_kind(k8s, capability_model, "Service", "*", trace=trace)
                endpoints = _list_kind(k8s, capability_model, endpoint_kind, "*", trace=trace)
                payload = _service_endpoints_map(services, endpoints, endpoint_kind)
                missing = list(payload.get("services_without_endpoints") or [])
                evs.append(
                    _evidence(
                        ev_type="services_without_endpoints",
                        subject={"kind": "Service", "name": "*", "namespace": "*"},
                        content=json.dumps(
                            {
                                "count": len(missing),
                                "services": missing,
                                "services_without_endpoints": missing,
                                "endpoint_kind": endpoint_kind,
                            },
                            sort_keys=True,
                        ),
                        verify_commands=["kubectl get svc -A", f"kubectl get {endpoint_kind.lower()} -A"],
                    )
                )
            elif operation == "SERVICE_ENDPOINTS_FOR_NAME":
                endpoint_kind = str(inputs.get("endpoint_kind") or "EndpointSlice")
                svc_name = str(inputs.get("name") or "").strip()
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                services = _list_kind(
                    k8s,
                    capability_model,
                    "Service",
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                endpoints = _list_kind(
                    k8s,
                    capability_model,
                    endpoint_kind,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                mapping = _service_endpoints_map(services, endpoints, endpoint_kind)
                without = set(mapping.get("services_without_endpoints") or [])
                refs: List[str] = []
                for svc in services:
                    m = _meta(svc)
                    if not (m.get("name") and m.get("namespace")):
                        continue
                    ref = f"{m.get('namespace')}/{m.get('name')}"
                    if svc_name and str(m.get("name")) != svc_name:
                        continue
                    refs.append(ref)
                per_service = [
                    {"service": ref, "endpoints_count": 0 if ref in without else 1}
                    for ref in sorted(refs)
                ]
                payload = {
                    "endpoint_kind": endpoint_kind,
                    "services": per_service,
                    "service_count": len(per_service),
                    "services_without_endpoints": [r for r in sorted(refs) if r in without],
                }
                evs.append(
                    _evidence(
                        ev_type="service_endpoints_for_name",
                        subject={"kind": "Service", "name": svc_name or "*", "namespace": ns_scope},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get svc -A", f"kubectl get {endpoint_kind.lower()} -A"],
                    )
                )
            elif operation == "FILTER_ANNOTATION":
                annotation_key = str(inputs.get("annotation_key") or "").strip()
                annotation_val = inputs.get("annotation_value")
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or kind) or (inputs.get("kind") or kind)
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                matches = []
                for obj in items:
                    meta = (obj.get("metadata") or {}) if isinstance(obj, dict) else {}
                    anns = meta.get("annotations") or {}
                    if annotation_key in anns and (annotation_val in (None, "", anns.get(annotation_key))):
                        ns_val = str(meta.get("namespace") or "")
                        name_val = str(meta.get("name") or "")
                        if name_val:
                            matches.append(f"{ns_val}/{name_val}" if ns_val else name_val)
                evs.append(
                    _evidence(
                        ev_type="pods_with_annotation",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(
                            {
                                "count": len(matches),
                                "items": sorted(matches),
                                "annotation_key": annotation_key,
                                "annotation_value": annotation_val,
                            },
                            sort_keys=True,
                        ),
                        verify_commands=[
                            f"kubectl get pods -A -o json | jq '.items[] | select(.metadata.annotations[\"{annotation_key}\"]) | .metadata.name'"
                        ],
                    )
                )
            elif operation == "FILTER_BAD_PODS":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or kind) or (inputs.get("kind") or kind)
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    label_selector=inputs.get("label_selector"),
                    field_selector=inputs.get("field_selector"),
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                summary = _summarize_bad_pods(items)
                scope_flag = _kubectl_get_scope_arg(canonical, ns_scope, capability_model).strip()
                kubectl_scope = f" {scope_flag}" if scope_flag else ""
                evs.append(
                    _evidence(
                        ev_type="bad_pod_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=[
                            f"kubectl get pods{kubectl_scope}".strip(),
                            "kubectl get pods -A -o json | jq '.items[] | {pod:(.metadata.namespace+\"/\"+.metadata.name),phase:.status.phase,ready:([.status.conditions[]? | select(.type==\"Ready\") | .status][0]),waiting:[.status.containerStatuses[]?.state.waiting.reason]}'",
                        ],
                    )
                )
            elif operation == "WORKLOAD_READINESS_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or kind) or (inputs.get("kind") or kind)
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                summary = _workload_readiness_summary(items, canonical)
                evs.append(
                    _evidence(
                        ev_type="workload_readiness_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=[f"kubectl get {canonical.lower()} {_kubectl_get_scope_arg(canonical, ns_scope, capability_model)}"],
                    )
                )
            elif operation in {"JOB_FAILURE_SUMMARY", "CRONJOB_FAILURE_SUMMARY"}:
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or kind) or (inputs.get("kind") or kind)
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                summary = _job_failure_summary(items, canonical)
                evs.append(
                    _evidence(
                        ev_type="job_failure_summary" if operation == "JOB_FAILURE_SUMMARY" else "cronjob_failure_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=[f"kubectl get {canonical.lower()} {_kubectl_get_scope_arg(canonical, ns_scope, capability_model)}"],
                    )
                )
            elif operation == "HPA_STATUS_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or kind) or (inputs.get("kind") or kind)
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                summary = _hpa_status_summary(items)
                evs.append(
                    _evidence(
                        ev_type="hpa_status_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=["kubectl get hpa -A"],
                    )
                )
            elif operation == "NETWORKPOLICY_SUMMARY":
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    "NetworkPolicy",
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                refs = []
                for obj in items:
                    m = _meta(obj)
                    if m.get("name"):
                        ref = f"{m.get('namespace')}/{m.get('name')}" if m.get("namespace") else str(m.get("name"))
                        refs.append(ref)
                payload = {"count": len(refs), "policies": sorted(refs)[:100]}
                evs.append(
                    _evidence(
                        ev_type="networkpolicy_summary",
                        subject={"kind": "NetworkPolicy", "name": "*", "namespace": ns_scope},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get networkpolicy -A"],
                    )
                )
            elif operation == "LB_PENDING_SUMMARY":
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                services = _list_kind(
                    k8s,
                    capability_model,
                    "Service",
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                payload = _lb_pending_summary(services)
                evs.append(
                    _evidence(
                        ev_type="lb_pending_summary",
                        subject={"kind": "Service", "name": "*", "namespace": ns_scope},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get svc -A"],
                    )
                )
            elif operation == "PVC_PENDING_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or "PersistentVolumeClaim") or "PersistentVolumeClaim"
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                payload = _pvc_pending_summary(items)
                evs.append(
                    _evidence(
                        ev_type="pvc_pending_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get pvc -A"],
                    )
                )
            elif operation == "PV_BINDING_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or "PersistentVolume") or "PersistentVolume"
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    "*",
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                payload = _pv_binding_summary(items)
                evs.append(
                    _evidence(
                        ev_type="pv_binding_summary",
                        subject={"kind": canonical, "name": "*", "namespace": "*"},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get pv"],
                    )
                )
            elif operation == "VOLUME_RELATED_EVENT_FILTER":
                events = _events_from_prior(prior)
                filtered = []
                for row in events:
                    text = f"{row.get('reason','')} {row.get('message','')}".lower()
                    if any(tok in text for tok in ["mount", "volume", "attach", "detach", "pvc", "persistentvolume"]):
                        filtered.append({"reason": row.get("reason"), "message": row.get("message")})
                payload = {"count": len(filtered), "volume_error_events": filtered[: int(inputs.get("top_k") or 30)]}
                evs.append(
                    _evidence(
                        ev_type="volume_related_event_filter",
                        subject={"kind": "Event", "name": "*", "namespace": ns or "*"},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get events -A"],
                    )
                )
            elif operation == "IMAGE_PULL_ERROR_SUMMARY":
                canonical = capability_model.resolve_kind_aliases(inputs.get("kind") or "Pod") or "Pod"
                ns_scope = inputs.get("namespace", ns if ns is not None else "*")
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                payload = _image_pull_error_summary(items)
                evs.append(
                    _evidence(
                        ev_type="image_pull_error_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get pods -A"],
                    )
                )
            elif operation == "SERVICEACCOUNT_PERMISSIONS_SUMMARY":
                coverage = None
                for ev in reversed(prior):
                    if ev.get("type") == "coverage_report":
                        coverage = ev.get("content")
                        break
                payload = {
                    "visibility": "capability_snapshot_only",
                    "note": "ServiceAccount impersonation is not performed in deterministic path.",
                    "coverage_report_present": coverage is not None,
                    "serviceaccount_name": inputs.get("name"),
                    "namespace": inputs.get("namespace") if inputs.get("namespace") not in ("", None) else "*",
                }
                evs.append(
                    _evidence(
                        ev_type="serviceaccount_permissions_summary",
                        subject={"kind": "ServiceAccount", "name": inputs.get("name") or "*", "namespace": inputs.get("namespace") or "*"},
                        content=json.dumps(payload, sort_keys=True),
                        verify_commands=["kubectl get sa -A"],
                    )
                )
            elif operation in {"CHANGE_SUMMARY", "ROOT_CAUSE_PATTERNS", "SIMILARITY_CLUSTER"}:
                hits = _memory_hits_from_prior(prior)
                payload = _group_memory_hits(hits, operation)
                evs.append(
                    _evidence(
                        ev_type=operation.lower(),
                        subject={"kind": "Memory", "name": "*", "namespace": None},
                        content=json.dumps(payload, sort_keys=True),
                        source="semantic_memory",
                    )
                )
            elif operation in {"CHANGE_FEED", "TIMELINE_DIFF_SUMMARY"}:
                timeline = _timeline_from_prior(prior)
                if operation == "CHANGE_FEED":
                    top_k = max(int(inputs.get("top_k") or 20), 1)
                    payload = {"changes": timeline[:top_k], "count": len(timeline)}
                else:
                    diffs: List[Dict[str, Any]] = []
                    for idx in range(len(timeline) - 1):
                        newer = timeline[idx]
                        older = timeline[idx + 1]
                        diffs.append(
                            {
                                "newer_ts": newer.get("ts"),
                                "older_ts": older.get("ts"),
                                "changed": str(newer.get("fingerprint")) != str(older.get("fingerprint")),
                            }
                        )
                    payload = {"diff_summaries": diffs, "count": len(diffs)}
                evs.append(
                    _evidence(
                        ev_type=operation.lower(),
                        subject={"kind": "Memory", "name": "*", "namespace": None},
                        content=json.dumps(payload, sort_keys=True),
                        source="semantic_memory",
                    )
                )
            elif operation == "RUNBOOK_SUGGEST":
                incident_text = str(inputs.get("incident_text") or "").lower()
                for ev in prior:
                    if ev.get("type") != "log_diagnosis":
                        continue
                    try:
                        payload = json.loads(str(ev.get("content") or "{}"))
                    except Exception:
                        payload = {}
                    klass = str(payload.get("class") or "").lower()
                    if klass:
                        incident_text += f" {klass}"
                category = "general"
                if any(tok in incident_text for tok in ["imagepullbackoff", "errimagepull"]):
                    category = "image-pull"
                elif any(tok in incident_text for tok in ["failedscheduling", "insufficient memory", "taint"]):
                    category = "scheduling"
                elif any(tok in incident_text for tok in ["crashloopbackoff", "oomkilled"]):
                    category = "crashloop"
                runbooks = {
                    "image-pull": [
                        "Check image name and tag in workload spec.",
                        "Verify image pull secret exists and is referenced.",
                        "Inspect pod events for registry/auth errors.",
                    ],
                    "scheduling": [
                        "Review node allocatable CPU/memory and taints.",
                        "Check pod resource requests/limits and tolerations.",
                        "Scale cluster or adjust constraints.",
                    ],
                    "crashloop": [
                        "Inspect container logs for startup errors.",
                        "Check probes, env/config, and dependencies.",
                        "Verify resource limits to avoid OOM restarts.",
                    ],
                    "general": [
                        "Inspect warning events in the affected namespace.",
                        "Describe the resource and owner chain.",
                        "Collect logs and compare with similar incidents.",
                    ],
                }
                payload = {"category": category, "runbook_steps": runbooks.get(category, runbooks["general"])}
                evs.append(
                    _evidence(
                        ev_type="runbook_suggest",
                        subject={"kind": "Runbook", "name": category, "namespace": None},
                        content=json.dumps(payload, sort_keys=True),
                    )
                )
            elif operation in {"KUBECTL_OUTPUT_SUMMARY", "YAML_REVIEW_SUMMARY"}:
                raw = str(inputs.get("raw_input") or objective.question or "").strip()
                diagnosis = _parse_log_diagnosis(raw)
                if operation == "KUBECTL_OUTPUT_SUMMARY":
                    payload = {
                        "detected_section_types": ["kubectl_output"],
                        "key_fields": diagnosis.get("extracted_entities") or {},
                        "suggested_next_commands": ["kubectl describe <kind> <name> -n <ns>", "kubectl get events -n <ns> --sort-by=.lastTimestamp"],
                    }
                    ev_type = "kubectl_output_summary"
                else:
                    kinds = []
                    for line in raw.splitlines():
                        match = re.match(r"^\s*kind\s*:\s*([A-Za-z0-9.]+)\s*$", line.strip(), re.IGNORECASE)
                        if match:
                            kinds.append(match.group(1))
                    payload = {
                        "kinds_detected": sorted(set(kinds)),
                        "common_issues": [diagnosis.get("class")],
                        "safe_suggestions": [
                            "Validate apiVersion/kind compatibility with cluster version.",
                            "Check namespace/name references and selectors.",
                        ],
                    }
                    ev_type = "yaml_review_summary"
                evs.append(
                    _evidence(
                        ev_type=ev_type,
                        subject={"kind": "InputArtifact", "name": operation, "namespace": None},
                        content=json.dumps(payload, sort_keys=True),
                        source="log_parser",
                    )
                )
            else:
                canonical = capability_model.resolve_kind_aliases(kind) or kind
                ns_scope = ns if ns is not None else "*"
                items = _list_kind(
                    k8s,
                    capability_model,
                    canonical,
                    ns_scope,
                    label_selector=inputs.get("label_selector"),
                    field_selector=inputs.get("field_selector"),
                    limit=int(inputs["limit"]) if "limit" in inputs and inputs.get("limit") is not None else None,
                    trace=trace,
                )
                groupby = str(inputs.get("groupby") or "none")
                summary: Dict[str, Any]
                if canonical.lower() == "pod" and groupby == "namespace":
                    summary = _pod_count_by_namespace_and_phase(items)
                elif groupby == "namespace":
                    summary = _count_by_namespace(items)
                else:
                    summary = {"count": len(items)}
                evs.append(
                    _evidence(
                        ev_type="aggregate_summary",
                        subject={"kind": canonical, "name": "*", "namespace": ns_scope},
                        content=json.dumps(summary, sort_keys=True),
                        verify_commands=[
                            f"kubectl get {canonical.lower()} {_kubectl_get_scope_arg(canonical, ns_scope, capability_model)}".strip()
                        ],
                    )
                )

        elif step.step_type == StepType.SNAPSHOT:
            evs.append(
                _evidence(
                    ev_type="snapshot",
                    subject={"kind": kind, "name": name, "namespace": ns},
                    content=f"snapshot captured for kind={kind}",
                    source="planner",
                )
            )

    except ApiException as exc:
        code = "API_ERROR"
        blocking = False
        if getattr(exc, "status", None) == 404:
            if step.step_type == StepType.LOGS:
                code = "LOGS_UNAVAILABLE"
                blocking = True
            else:
                code = "NOT_FOUND"
                statement = f"{kind} {name or ''} not found".strip()
                evs.append(
                    _evidence(
                        ev_type="non_existence",
                        subject={"kind": kind, "name": name, "namespace": ns},
                        content=statement,
                        non_existence_statement=statement,
                    )
                )
                existence.append({"kind": kind, "name": name, "namespace": ns, "exists": False})
        elif getattr(exc, "status", None) == 403:
            code = "RBAC_DENIED"
            blocking = True
        gaps.append(
            _gap(
                code,
                format_api_exception_text(exc, kind=kind, name=name, namespace=ns),
                step.step_id,
                blocking=blocking,
            )
        )
    except Exception as exc:  # pragma: no cover - defensive behavior
        msg = str(exc)
        if isinstance(exc, ValueError) and "Ambiguous resource name" in msg:
            gaps.append(_gap("AMBIGUOUS_NAME", msg, step.step_id))
            stop = True
        elif isinstance(exc, ValueError) and "not found" in msg.lower():
            gaps.append(_gap("NOT_FOUND", msg, step.step_id))
            stop = True
        else:
            gaps.append(_gap("EXECUTION_ERROR", msg, step.step_id))

    for g in gaps:
        if g.get("code") in BLOCKING_GAP_CODES:
            g["blocking"] = True
    blocked = any(bool(g.get("blocking")) for g in gaps)
    return evs, existence, gaps, stop or blocked


def execute_plan(
    plan: Plan,
    objective: Objective,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    *,
    round_index: int,
    trace: Optional[TraceRecorder] = None,
) -> EvidenceBundle:
    evidence_items: List[Dict[str, Any]] = []
    existence_results: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    blocked = False
    resolved_bindings: Dict[tuple[str, str], Dict[str, Any]] = {}
    log_binding: Dict[str, Any] = {}

    for step in plan.steps:
        if hasattr(step, "model_copy"):
            step_exec = step.model_copy(deep=True)
        else:
            step_exec = copy.deepcopy(step)
        inputs = step_exec.inputs or {}
        step_kind = str(inputs.get("kind") or (objective.target_kinds[0] if objective.target_kinds else "Pod"))
        step_name = inputs.get("name") or objective.scope.name
        step_ns = inputs.get("namespace", objective.scope.namespace)
        if not step_name and step.step_type in {StepType.GET, StepType.EVENTS, StepType.LOGS, StepType.RESOLVE, StepType.RELATED, StepType.OWNER_CHAIN}:
            if log_binding.get("name"):
                step_exec.inputs["name"] = log_binding.get("name")
            if step_exec.inputs.get("namespace") in (None, "*") and log_binding.get("namespace"):
                step_exec.inputs["namespace"] = log_binding.get("namespace")
            if not step_exec.inputs.get("kind") and log_binding.get("kind"):
                step_exec.inputs["kind"] = log_binding.get("kind")
        if step.step_type != StepType.RESOLVE and step_name and step_ns in (None, "*"):
            key = ((capability_model.resolve_kind_aliases(step_kind) or step_kind).lower(), step_name)
            bound = resolved_bindings.get(key)
            if bound and bound.get("namespace"):
                step_exec.inputs["namespace"] = bound["namespace"]

        if trace:
            with trace.span(f"executor_{step_exec.step_type.value.lower()}"):
                step_evs, step_exists, step_gaps, stop = _execute_step(
                    step_exec,
                    objective,
                    k8s,
                    capability_model,
                    prior_evidence=evidence_items,
                    trace=trace,
                )
        else:
            step_evs, step_exists, step_gaps, stop = _execute_step(
                step_exec,
                objective,
                k8s,
                capability_model,
                prior_evidence=evidence_items,
                trace=None,
            )
        evidence_items.extend(step_evs)
        existence_results.extend(step_exists)
        gaps.extend(step_gaps)

        if step_exec.step_type == StepType.RESOLVE:
            for ev in step_evs:
                if ev.get("type") == "resolve_result":
                    subj = ev.get("subject") or {}
                    if subj.get("kind") and subj.get("name") and subj.get("namespace"):
                        resolved_bindings[(str(subj["kind"]).lower(), str(subj["name"]))] = {"namespace": subj["namespace"]}
        if step_exec.step_type == StepType.LOG_PARSE:
            for ev in step_evs:
                if ev.get("type") != "log_diagnosis":
                    continue
                try:
                    payload = json.loads(str(ev.get("content") or "{}"))
                except Exception:
                    payload = {}
                entities = payload.get("extracted_entities") or {}
                if isinstance(entities, dict):
                    if entities.get("name"):
                        log_binding["name"] = entities.get("name")
                    if entities.get("namespace"):
                        log_binding["namespace"] = entities.get("namespace")
                    if entities.get("kind"):
                        log_binding["kind"] = entities.get("kind")

        if any(g.get("blocking") for g in step_gaps):
            blocked = True
        if stop:
            break

    return EvidenceBundle(
        plan_id=plan.plan_id,
        round_index=round_index,
        ts=time.time(),
        cluster_context=k8s.context.name,
        evidence_items=evidence_items,
        existence_results=existence_results,
        gaps=gaps,
        blocked=blocked,
    )


def execute_objective(
    objective: Objective,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot],
    k8s: K8sClient,
    *,
    max_rounds: int = 2,
    trace: Optional[TraceRecorder] = None,
) -> ObjectiveExecutionResult:
    result = ObjectiveExecutionResult(objective=objective)
    current_plan = planner(objective, capability_model, catalog=catalog)

    for round_index in range(1, max_rounds + 1):
        result.plans.append(current_plan)
        bundle = execute_plan(
            current_plan,
            objective=objective,
            k8s=k8s,
            capability_model=capability_model,
            round_index=round_index,
            trace=trace,
        )
        result.round_bundles.append(bundle)

        reflection = reflect_round(
            objective=objective,
            plan=current_plan,
            bundle=bundle,
            round_index=round_index,
            max_rounds=max_rounds,
        )
        result.reflections.append(reflection)

        if bundle.blocked:
            result.blocked = True
            break
        if reflection.objective_satisfied:
            break
        if not reflection.proposed_next_steps:
            break

        current_plan = Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=current_plan.template_id,
            steps=reflection.proposed_next_steps,
            planner_mode="reflective",
            reasons=[f"round {round_index} reflection: {reflection.reason}"],
        )

    return result


def execute_from_plan(
    *,
    objective: Objective,
    initial_plan: Plan,
    capability_model: ClusterCapabilityModel,
    k8s: K8sClient,
    max_rounds: int = 2,
    trace: Optional[TraceRecorder] = None,
) -> ObjectiveExecutionResult:
    """
    Execute an already-compiled plan and iterate via reflect when needed.
    This is used by the canonical LLM-first pipeline path.
    """
    result = ObjectiveExecutionResult(objective=objective)
    current_plan = initial_plan

    for round_index in range(1, max_rounds + 1):
        result.plans.append(current_plan)
        bundle = execute_plan(
            current_plan,
            objective=objective,
            k8s=k8s,
            capability_model=capability_model,
            round_index=round_index,
            trace=trace,
        )
        result.round_bundles.append(bundle)

        reflection = reflect_round(
            objective=objective,
            plan=current_plan,
            bundle=bundle,
            round_index=round_index,
            max_rounds=max_rounds,
        )
        result.reflections.append(reflection)

        if bundle.blocked:
            result.blocked = True
            break
        if reflection.objective_satisfied:
            break
        if not reflection.proposed_next_steps:
            break

        current_plan = Plan(
            plan_id=str(uuid.uuid4()),
            objective=objective,
            template_id=current_plan.template_id,
            steps=reflection.proposed_next_steps,
            planner_mode=current_plan.planner_mode,
            reasons=[f"round {round_index} reflection: {reflection.reason}"],
        )

    return result

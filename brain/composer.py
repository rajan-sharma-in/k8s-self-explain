from __future__ import annotations

import json
import re
from typing import Dict, List

from pydantic import BaseModel, ConfigDict, Field

from .executor import ObjectiveExecutionResult
from .objective import Objective, ObjectiveOperation


class FinalAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lane: str
    claim: str
    answer_data: Dict[str, object] = Field(default_factory=dict)
    evidence_refs: List[str] = Field(default_factory=list)
    missing_context: List[str] = Field(default_factory=list)
    next_steps: List[str] = Field(default_factory=list)
    verify_commands: List[str] = Field(default_factory=list)
    non_existence_statements: List[str] = Field(default_factory=list)


def _ev_by_type(items: List[Dict], ev_type: str) -> List[Dict]:
    return [item for item in items if item.get("type") == ev_type]


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for item in items:
        norm = item.strip()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    return out


def _extract_count(summary: str) -> str:
    match = re.search(r"count=(\d+)", summary)
    if match:
        return match.group(1)
    return "unknown"


def _json_payload(content: str) -> Dict:
    try:
        return json.loads(str(content or "{}"))
    except Exception:
        return {}


def _first_payload(evidence: List[Dict], ev_type: str) -> Dict:
    rows = _ev_by_type(evidence, ev_type)
    if not rows:
        return {}
    return _json_payload(rows[0].get("content"))


def _compose_legacy(plan, bundle) -> FinalAnswer:
    evidence_items = list(getattr(bundle, "evidence_items", []) or [])
    evidence_refs = [str(ev.get("evidence_id")) for ev in evidence_items if ev.get("evidence_id")]
    missing = [f"{g.get('code')}: {g.get('message')}" for g in (getattr(bundle, "gaps", []) or [])]
    claim = "Insufficient evidence to answer."
    list_summary = _ev_by_type(evidence_items, "list_summary")
    if list_summary:
        claim = str(list_summary[0].get("content"))
    return FinalAnswer(
        lane=str(getattr(plan, "intent", "UNKNOWN")).upper(),
        claim=claim,
        answer_data={},
        evidence_refs=_dedupe(evidence_refs),
        missing_context=_dedupe(missing),
        next_steps=[],
        verify_commands=[],
        non_existence_statements=[],
    )


def compose_answer(objective: Objective, result: ObjectiveExecutionResult) -> FinalAnswer:
    # Backward-compatible path: old signature compose_answer(plan, bundle)
    if not isinstance(objective, Objective) or not isinstance(result, ObjectiveExecutionResult):
        return _compose_legacy(objective, result)

    evidence = result.all_evidence
    gaps = result.all_gaps
    existence = result.all_existence_results
    latest_reflection = result.reflections[-1] if result.reflections else None

    evidence_refs = [str(ev.get("evidence_id")) for ev in evidence if ev.get("evidence_id")]
    missing_context = [f"{g.get('code')}: {g.get('message')}" for g in gaps]

    non_existence = [
        str(ev.get("non_existence_statement"))
        for ev in evidence
        if ev.get("type") == "non_existence" and ev.get("non_existence_statement")
    ]
    for ex in existence:
        if ex.get("exists") is False:
            statement = f"{ex.get('kind')} {ex.get('name') or ''} not found in scope {ex.get('namespace')}".strip()
            non_existence.append(statement)

    claim = "Insufficient evidence to answer."
    answer_data: Dict[str, object] = {}
    verify_commands: List[str] = []
    next_steps: List[str] = []
    template_id = result.plans[-1].template_id if result.plans else ""
    handled_template = False

    if non_existence:
        claim = non_existence[0]
    elif template_id in {"CLUSTER_HEALTH_SUMMARY", "NAMESPACE_HEALTH_SUMMARY"}:
        bad = _first_payload(evidence, "bad_pod_summary")
        node = _first_payload(evidence, "node_conditions_summary")
        warn = _first_payload(evidence, "top_event_reasons")
        answer_data = {
            "bad_pods_total": int(bad.get("total_bad") or 0),
            "bad_pods_by_reason": bad.get("by_waiting_reason") or {},
            "not_ready_nodes": node.get("not_ready_nodes") or [],
            "top_warnings": warn.get("reasons") or [],
        }
        claim = (
            f"Cluster health: {answer_data.get('bad_pods_total', 0)} bad pods, "
            f"{len(answer_data.get('not_ready_nodes', []))} not-ready nodes, "
            f"{len(answer_data.get('top_warnings', []))} warning categories."
        )
        handled_template = True
    elif template_id == "TOP_WARNINGS_EVENTS":
        payload = _first_payload(evidence, "top_event_reasons")
        answer_data = payload
        reasons = payload.get("reasons") or []
        claim = f"Top warning reasons found: {len(reasons)} categories."
        if reasons:
            first = reasons[0]
            claim += f" Highest is {first.get('reason')} ({first.get('count')})."
        handled_template = True
    elif template_id == "WORKLOAD_NOT_READY_SUMMARY":
        rows = [_json_payload(ev.get("content")) for ev in _ev_by_type(evidence, "workload_readiness_summary")]
        by_kind: Dict[str, int] = {}
        examples: List[str] = []
        total = 0
        for row in rows:
            kind = str(row.get("kind") or "Workload")
            count = int(row.get("not_ready_total") or 0)
            total += count
            by_kind[kind] = by_kind.get(kind, 0) + count
            examples.extend(list(row.get("examples") or []))
        answer_data = {"not_ready_total": total, "by_kind": by_kind, "examples": examples[:20]}
        claim = f"Found {total} workloads not ready."
        handled_template = True
    elif template_id == "JOB_CRONJOB_FAILURES":
        job = _first_payload(evidence, "job_failure_summary")
        cron = _first_payload(evidence, "cronjob_failure_summary")
        warn = _first_payload(evidence, "top_event_reasons")
        answer_data = {"jobs": job, "cronjobs": cron, "top_warnings": warn.get("reasons") or []}
        jf = int(job.get("failed_total") or 0)
        cf = int(cron.get("failed_total") or 0)
        claim = f"Detected {jf} failed Jobs and {cf} failed CronJobs."
        handled_template = True
    elif template_id == "HPA_STATUS":
        payload = _first_payload(evidence, "hpa_status_summary")
        answer_data = payload
        claim = (
            f"HPA summary: {int(payload.get('total_hpas') or 0)} HPAs, "
            f"{int(payload.get('scaling_limited') or 0)} scaling-limited, "
            f"{int(payload.get('missing_metrics') or 0)} with metrics issues."
        )
        handled_template = True
    elif template_id in {"SERVICE_DIAGNOSE", "LB_PENDING_DIAGNOSE"}:
        endpoints = _first_payload(evidence, "service_endpoints_for_name")
        lb = _first_payload(evidence, "lb_pending_summary")
        if endpoints:
            answer_data = endpoints
            claim = f"Service endpoint check complete for {int(endpoints.get('service_count') or 0)} service entries."
        elif lb:
            answer_data = lb
            claim = f"Found {int(lb.get('count') or 0)} LoadBalancer services pending external address."
        handled_template = bool(endpoints or lb)
    elif template_id == "INGRESS_DIAGNOSE":
        payload = _first_payload(evidence, "top_event_reasons")
        answer_data = payload
        claim = "Ingress diagnostics completed with warning event summary."
        handled_template = True
    elif template_id == "NETWORKPOLICY_IMPACT":
        payload = _first_payload(evidence, "networkpolicy_summary")
        answer_data = payload
        claim = f"Found {int(payload.get('count') or 0)} NetworkPolicies in scope."
        handled_template = True
    elif template_id == "PVC_PENDING_DIAGNOSE":
        payload = _first_payload(evidence, "pvc_pending_summary")
        answer_data = payload
        claim = f"Found {int(payload.get('count') or 0)} pending PVCs."
        handled_template = True
    elif template_id == "PV_BINDING_SUMMARY":
        payload = _first_payload(evidence, "pv_binding_summary")
        answer_data = payload
        claim = f"PV binding summary collected for {int(payload.get('total') or 0)} volumes."
        handled_template = True
    elif template_id == "VOLUME_MOUNT_ERRORS":
        payload = _first_payload(evidence, "volume_related_event_filter")
        answer_data = payload
        claim = f"Found {int(payload.get('count') or 0)} volume-related warning events."
        handled_template = True
    elif template_id == "IMAGE_PULL_ERRORS":
        payload = _first_payload(evidence, "image_pull_error_summary")
        answer_data = payload
        claim = f"Detected {int(payload.get('count') or 0)} pods with image pull failures."
        handled_template = True
    elif template_id == "SERVICEACCOUNT_PERMISSIONS":
        payload = _first_payload(evidence, "serviceaccount_permissions_summary")
        answer_data = payload
        claim = "ServiceAccount permission visibility report generated from capability snapshot."
        handled_template = True
    elif template_id == "CONFIG_CHANGE_SUMMARY":
        payload = _first_payload(evidence, "change_summary")
        answer_data = payload
        claim = f"Configuration change summary returned {int(payload.get('count') or 0)} records."
        handled_template = True
    elif template_id == "RECENT_CHANGES_FEED":
        payload = _first_payload(evidence, "change_feed")
        answer_data = payload
        claim = f"Recent changes feed contains {int(payload.get('count') or 0)} entries."
        handled_template = True
    elif template_id == "ROOT_CAUSE_PATTERNS":
        payload = _first_payload(evidence, "root_cause_patterns")
        answer_data = payload
        claim = "Root-cause pattern summary generated from memory hits."
        handled_template = True
    elif template_id == "RUNBOOK_SUGGEST":
        payload = _first_payload(evidence, "runbook_suggest")
        answer_data = payload
        claim = f"Suggested runbook category: {payload.get('category') or 'general'}."
        handled_template = True
    elif template_id == "KUBECTL_OUTPUT_EXPLAIN":
        payload = _first_payload(evidence, "kubectl_output_summary")
        answer_data = payload
        claim = "Parsed kubectl output and generated next diagnostic commands."
        handled_template = True
    elif template_id == "YAML_REVIEW":
        payload = _first_payload(evidence, "yaml_review_summary")
        answer_data = payload
        claim = "YAML review completed with detected kinds and safe suggestions."
        handled_template = True

    if handled_template:
        pass
    elif objective.operation == ObjectiveOperation.COUNT:
        bad_pod_summary = _ev_by_type(evidence, "bad_pod_summary")
        if bad_pod_summary:
            payload = _json_payload(bad_pod_summary[0].get("content"))
            answer_data = payload
            total_bad = int(payload.get("total_bad") or 0)
            total_pods = int(payload.get("total_pods") or 0)
            by_phase = payload.get("by_phase") or {}
            by_reason = payload.get("by_waiting_reason") or {}
            not_ready = int(payload.get("not_ready_count") or 0)
            pods = payload.get("pods") or []
            if total_bad > 0:
                claim = f"Found {total_bad} pods in error stage out of {total_pods} checked."
            else:
                claim = f"No pods are currently in error stage out of {total_pods} checked."
            phase_bits = [f"{k}={v}" for k, v in sorted(by_phase.items())]
            reason_bits = [f"{k}={v}" for k, v in sorted(by_reason.items())]
            detail_parts: List[str] = []
            if phase_bits:
                detail_parts.append("by phase: " + ", ".join(phase_bits[:6]))
            if reason_bits:
                detail_parts.append("by waiting reason: " + ", ".join(reason_bits[:6]))
            if not_ready:
                detail_parts.append(f"Ready=false: {not_ready}")
            if detail_parts:
                claim += " Breakdown: " + "; ".join(detail_parts) + "."
            if pods:
                claim += f" Examples: {', '.join(str(p) for p in pods[:8])}."
            claim += " 'Error stage' means Pending/Failed/Unknown phase, Ready=false, or known wait reasons."
        else:
            ns_without = _ev_by_type(evidence, "namespaces_without_pods")
            if ns_without:
                payload = _json_payload(ns_without[0].get("content"))
                answer_data = payload
                names = payload.get("namespaces") or []
                claim = f"Found {len(names)} namespaces without pods."
                if names:
                    claim += f" Namespaces: {', '.join(str(n) for n in names[:20])}"
            else:
                summaries = _ev_by_type(evidence, "list_summary")
                grouped = _ev_by_type(evidence, "pod_count_by_namespace_phase")
                if grouped:
                    try:
                        payload = grouped[0].get("content") or "{}"
                        breakdown = json.loads(payload)
                    except Exception:
                        breakdown = {}
                    asks_ns_without_pods = bool(
                        re.search(r"\b(namespace|namespaces)\b.*\b(without|no|does not have)\b.*\bpod", objective.normalized_question)
                        or re.search(r"\bpod\b.*\bmissing\b.*\bnamespace", objective.normalized_question)
                    )
                    if asks_ns_without_pods:
                        ns_rows = _ev_by_type(evidence, "namespace_list")
                        all_namespaces = sorted(
                            {
                                str((ev.get("subject") or {}).get("name"))
                                for ev in ns_rows
                                if (ev.get("subject") or {}).get("name")
                            }
                        )
                        with_pods = sorted(str(ns) for ns in (breakdown or {}).keys())
                        if all_namespaces:
                            without_pods = sorted(set(all_namespaces) - set(with_pods))
                            if without_pods:
                                claim = f"Yes. Namespaces without pods: {', '.join(without_pods)}"
                            else:
                                claim = "No. Every namespace has at least one pod."
                        else:
                            claim = "Pod counts by namespace available, but namespace inventory is missing."
                            missing_context.append("Namespace inventory missing; cannot compute namespaces without pods exactly")
                    else:
                        parts = [f"{ns}={counts}" for ns, counts in sorted((breakdown or {}).items())]
                        claim = "Pods by namespace/phase: " + "; ".join(parts) if parts else "No pod counts by namespace available."
                elif summaries:
                    count = _extract_count(str(summaries[0].get("content", "")))
                    kind = objective.target_kinds[0] if objective.target_kinds else "resources"
                    claim = f"Counted {count} {kind} resources in scope."
                    answer_data = {"count": int(count) if str(count).isdigit() else None, "kind": kind}
    elif objective.operation == ObjectiveOperation.LIST:
        svc_wo_ep = _ev_by_type(evidence, "services_without_endpoints")
        if svc_wo_ep:
            payload = _json_payload(svc_wo_ep[0].get("content"))
            answer_data = payload
            services = payload.get("services") or []
            claim = f"Found {len(services)} services without endpoints."
            if services:
                claim += f" Services: {', '.join(str(n) for n in services[:20])}"
        pods_annot = _ev_by_type(evidence, "pods_with_annotation")
        if pods_annot:
            payload = _json_payload(pods_annot[0].get("content"))
            answer_data = payload
            items = payload.get("items") or []
            key = payload.get("annotation_key") or "annotation"
            claim = f"Found {len(items)} pods with annotation `{key}`."
            if items:
                claim += f" Pods: {', '.join(str(n) for n in items[:20])}"
        listed = [ev for ev in evidence if str(ev.get("type", "")).endswith("_list")]
        if listed and not svc_wo_ep and not pods_annot:
            kind = objective.target_kinds[0] if objective.target_kinds else "resources"
            names = [str((ev.get("subject") or {}).get("name")) for ev in listed[:8]]
            claim = f"Listed {len(listed)} {kind} resources. Examples: {', '.join(n for n in names if n)}"
            answer_data = {"count": len(listed), "kind": kind, "items": [n for n in names if n]}
    elif objective.operation == ObjectiveOperation.DESCRIBE:
        status_rows = [ev for ev in evidence if str(ev.get("type", "")).endswith("_status")]
        summaries = _ev_by_type(evidence, "list_summary")
        if status_rows:
            row = status_rows[0]
            subj = row.get("subject") or {}
            claim = f"{subj.get('kind')} {subj.get('name')} status: {row.get('content')}"
        elif summaries:
            kind = objective.target_kinds[0] if objective.target_kinds else "resources"
            count = _extract_count(str(summaries[0].get("content", "")))
            claim = f"Summarized {count} {kind} resources in scope."

            asks_memory = bool(
                re.search(r"\b(memory|ram)\b", objective.normalized_question)
                and re.search(r"\b(node|nodes)\b", objective.normalized_question)
            )
            if asks_memory:
                claim = "Node memory consumption is not available from this evidence path."
                missing_context.append("Metrics API data is required to report node RAM usage (e.g., Metrics Server / `kubectl top nodes`).")
                next_steps.append("Install Metrics Server and grant metrics API read access.")
                verify_commands.append("kubectl top nodes")
    elif objective.operation == ObjectiveOperation.EXISTS:
        get_rows = _ev_by_type(evidence, "resource_get")
        if get_rows:
            subj = get_rows[0].get("subject") or {}
            claim = f"{subj.get('kind')} {subj.get('name')} exists."
            answer_data = {"exists": True, "kind": subj.get("kind"), "name": subj.get("name"), "namespace": subj.get("namespace")}
        else:
            summaries = _ev_by_type(evidence, "list_summary")
            if summaries:
                kind = objective.target_kinds[0] if objective.target_kinds else "Resource"
                count = _extract_count(str(summaries[0].get("content", "")))
                if count != "unknown" and int(count) > 0:
                    claim = f"Yes. {kind} exists in scope."
                    answer_data = {"exists": True, "kind": kind}
                elif count != "unknown":
                    claim = f"No. {kind} does not exist in scope."
                    answer_data = {"exists": False, "kind": kind}
                else:
                    claim = "Existence check completed from list evidence."
    elif objective.operation == ObjectiveOperation.DIFF:
        diffs = _ev_by_type(evidence, "diff_result")
        if diffs:
            claim = f"Diff result: {diffs[0].get('content')}"
            answer_data = {"diff_result": diffs[0].get("content")}
        else:
            timeline = _ev_by_type(evidence, "memory_timeline")
            if timeline:
                claim = "Historical timeline retrieved but diff could not be established."
            else:
                claim = "Insufficient historical snapshots to compute change."
    elif objective.operation == ObjectiveOperation.DIAGNOSE:
        log_diag = _ev_by_type(evidence, "log_diagnosis")
        if log_diag:
            payload = _json_payload(log_diag[0].get("content"))
            answer_data = payload
            klass = payload.get("class") or "Unknown"
            key_lines = payload.get("key_lines") or []
            claim = f"Log analysis suggests `{klass}`."
            if key_lines:
                claim += f" Key evidence: {key_lines[0]}"
        elif latest_reflection and latest_reflection.diagnosis and latest_reflection.diagnosis.diagnosis_class:
            claim = f"Likely issue class: {latest_reflection.diagnosis.diagnosis_class}"
        else:
            status_rows = [ev for ev in evidence if str(ev.get("type", "")).endswith("_status")]
            event_rows = _ev_by_type(evidence, "event")
            if status_rows or event_rows:
                st = status_rows[0].get("content") if status_rows else "status unavailable"
                ev = event_rows[0].get("content") if event_rows else "no recent events"
                claim = f"Diagnosis evidence: status={st}; event={ev}"
    elif objective.operation == ObjectiveOperation.HOWTO:
        claim = "Generated operational guidance from current evidence and playbooks."
    elif objective.operation == ObjectiveOperation.CAPABILITIES:
        coverage = _ev_by_type(evidence, "coverage_report")
        prereq = _ev_by_type(evidence, "prerequisites_report")
        if coverage or prereq:
            claim = "Generated cluster capability coverage and prerequisite report."
            answer_data = {
                "coverage_report": _first_payload(evidence, "coverage_report"),
                "prerequisites_report": _first_payload(evidence, "prerequisites_report"),
            }
        if prereq:
            try:
                payload = json.loads(prereq[0].get("content") or "{}")
                for rec in payload.get("recommendations", []):
                    next_steps.append(str(rec))
            except Exception:
                pass
    elif objective.operation == ObjectiveOperation.SEMANTIC_SEARCH:
        hits = _ev_by_type(evidence, "memory_hit")
        if hits:
            claim = f"Found {len(hits)} relevant memory hits."
            answer_data = {"match_count": len(hits)}
        else:
            statuses = _ev_by_type(evidence, "memory_status")
            if statuses:
                try:
                    status_payload = json.loads(statuses[0].get("content") or "{}")
                except Exception:
                    status_payload = {}
                err = status_payload.get("error") or "semantic memory unavailable"
                claim = f"Semantic memory is not ready: {err}"
            else:
                claim = "No semantic memory evidence found."
                answer_data = {"match_count": 0}

    for ev in evidence:
        verify_commands.extend(ev.get("verify_commands") or [])

    if latest_reflection and latest_reflection.diagnosis and latest_reflection.diagnosis.playbook:
        playbook = latest_reflection.diagnosis.playbook
        next_steps.extend(playbook.suggested_fixes)
        verify_commands.extend(playbook.verify_commands)

    if latest_reflection and not latest_reflection.objective_satisfied and latest_reflection.proposed_next_steps:
        next_steps.extend(
            [
                f"Run next step {s.step_type.value} with inputs={s.inputs}"
                for s in latest_reflection.proposed_next_steps
            ]
        )

    if result.blocked:
        next_steps.append("Execution blocked by RBAC/log access. Grant permissions or provide narrower scope.")

    if any("MEMORY_NOT_READY" in m for m in missing_context):
        next_steps.append("Enable semantic memory dependencies (embeddings + qdrant) and retry.")
        verify_commands.append("curl -s http://localhost:7007/capabilities | jq '.memory_status'")
        verify_commands.append("make ingest")
    if any("INSUFFICIENT_HISTORY" in m for m in missing_context):
        next_steps.append("Ingest snapshots to memory, then retry this historical question.")
        verify_commands.append("make ingest")

    asks_count_and_names = bool(
        re.search(r"\bhow many\b", objective.normalized_question)
        and re.search(r"\b(name|names|list|what are)\b", objective.normalized_question)
    )
    if asks_count_and_names:
        has_count = bool(_ev_by_type(evidence, "list_summary") or _ev_by_type(evidence, "aggregate_summary"))
        has_names = any((ev.get("subject") or {}).get("name") for ev in evidence if str(ev.get("type", "")).endswith("_list"))
        if not has_count or not has_names:
            missing_context.append("OUTPUT_CONTRACT_UNMET: requested count and names but evidence is incomplete")
            next_steps.append("Run LIST with sufficient limit to include both count and names.")

    # Explicitly surface missing context even when claim exists.
    if not evidence:
        missing_context.append("No evidence collected")

    return FinalAnswer(
        lane=objective.operation.value,
        claim=claim,
        answer_data=answer_data,
        evidence_refs=_dedupe(evidence_refs),
        missing_context=_dedupe(missing_context),
        next_steps=_dedupe(next_steps),
        verify_commands=_dedupe(verify_commands),
        non_existence_statements=_dedupe(non_existence),
    )

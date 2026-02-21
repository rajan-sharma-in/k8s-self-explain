from __future__ import annotations

import logging

from fastapi import FastAPI, Header, Query
from kubernetes.client import ApiException
from pydantic import BaseModel

from .capabilities_report import build_capabilities_snapshot
from .capability_model import ClusterCapabilityModel
from .config import settings
from .k8s_client import K8sClient
from .llm.health import check_llm_health
from .llm.providers import rewrite_provider, selector_provider
from .memory.retrieve import memory_readiness, search_memory
from .pipeline import run as run_pipeline
from .trace import TraceRecorder

app = FastAPI(title="Self-Explain Brain")
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class AskRequest(BaseModel):
    q: str


@app.post("/ask")
def ask(
    req: AskRequest,
    debug: bool = Query(default=False),
    x_debug: str | None = Header(default=None, alias="X-Debug"),
):
    question = req.q or ""
    debug_enabled = bool(debug or str(x_debug or "").strip() == "1")
    trace = TraceRecorder()
    try:
        result = run_pipeline(question, trace=trace)
        objective = result["objective"]
        selection = result.get("selection") or {}
        execution = result["execution"]
        final = result["final"]
        capabilities = result["capabilities"]
        input_classification = result.get("input_classification") or {}
        normalized_query = result.get("normalized_query") or {}
        timing_ms = result.get("timing_ms") or trace.to_dict(include_annotations=False).get("timing_ms", {})
        trace_payload = result.get("trace") or trace.to_dict(include_annotations=True)
        request_id = str(trace_payload.get("request_id") or trace.request_id)
        total_ms = float(trace_payload.get("total_ms") or sum(float(v) for v in timing_ms.values()))
        slowest = sorted(timing_ms.items(), key=lambda kv: kv[1], reverse=True)[:3]
        logger.info(
            "ASK request_id=%s total_ms=%.2f slowest=%s",
            request_id,
            total_ms,
            ",".join(f"{k}:{round(v,2)}" for k, v in slowest),
        )
        if total_ms > 2000:
            logger.warning(
                "SLOW_REQUEST request_id=%s total_ms=%.2f breakdown=%s",
                request_id,
                total_ms,
                timing_ms,
            )
        return {
            "claim": final.claim,
            "answer_data": final.answer_data,
            "lane": final.lane,
            "objective": objective.model_dump(),
            "plans": [p.model_dump() for p in execution.plans],
            "evidence": execution.all_evidence,
            "evidence_refs": final.evidence_refs,
            "non_existence": final.non_existence_statements,
            "missing": final.missing_context,
            "next_steps": final.next_steps,
            "verify_commands": final.verify_commands,
            "gaps": execution.all_gaps,
            "selection": {
                "mode": selection.get("mode"),
                "template_id": selection.get("template_id"),
                "confidence": selection.get("confidence"),
                "params": selection.get("params"),
                "llm_error": selection.get("llm_error"),
                "latency_ms": selection.get("latency_ms"),
                "assumptions": selection.get("assumptions", []),
                "missing_inputs": selection.get("missing_inputs", []),
                "input_type": selection.get("input_type"),
                "derived_intent": selection.get("derived_intent"),
                "reason": selection.get("reason", ""),
            },
            "input_classification": input_classification,
            "normalized_query": normalized_query,
            "timing_ms": timing_ms,
            "trace": (
                trace_payload
                if debug_enabled
                else {
                    "request_id": request_id,
                    "selection_mode": selection.get("mode"),
                    "template_id": selection.get("template_id"),
                    "total_ms": round(total_ms, 2),
                }
            ),
            "capabilities": {
                "api_resources": capabilities.list_api_resources(),
                "crds": capabilities.list_crd_mappings(),
            },
            "error": None,
        }
    except Exception as exc:  # pragma: no cover - defensive runtime safety
        trace.annotate("error", str(exc))
        trace_payload = trace.to_dict(include_annotations=True)
        timing_ms = trace_payload.get("timing_ms", {})
        request_id = str(trace_payload.get("request_id") or trace.request_id)
        logger.exception("ASK request failed request_id=%s error=%s", request_id, exc)
        return {
            "claim": "",
            "answer_data": {},
            "lane": "ERROR",
            "objective": None,
            "plans": [],
            "evidence": [],
            "evidence_refs": [],
            "non_existence": [],
            "missing": [str(exc)],
            "next_steps": [],
            "verify_commands": [],
            "gaps": [{"code": "PIPELINE_ERROR", "message": str(exc), "blocking": True}],
            "selection": {
                "mode": "fallback",
                "template_id": None,
                "confidence": 0.0,
                "params": {},
                "llm_error": str(exc),
                "latency_ms": 0,
                "assumptions": [],
                "input_type": None,
                "derived_intent": None,
            },
            "input_classification": {},
            "normalized_query": {},
            "timing_ms": timing_ms,
            "trace": (
                trace_payload
                if debug_enabled
                else {
                    "request_id": request_id,
                    "selection_mode": "fallback",
                    "template_id": None,
                    "total_ms": round(float(trace_payload.get("total_ms", 0.0)), 2),
                }
            ),
            "capabilities": {"api_resources": [], "crds": []},
            "error": str(exc),
        }


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/capabilities")
def capabilities():
    try:
        k8s = K8sClient()
        capability_model = ClusterCapabilityModel.from_k8s(k8s)
        snapshot = build_capabilities_snapshot(k8s=k8s, capability_model=capability_model)
        return {"error": None, **snapshot}
    except Exception as exc:  # pragma: no cover
        return {
            "error": str(exc),
            "discovery_summary": {},
            "memory_status": {},
            "coverage_report": {},
            "prerequisites": {"findings": [], "recommendations": []},
        }


@app.get("/debug/latency")
def debug_latency():
    trace = TraceRecorder()
    report = {"checks": {}, "top_latency_causes": []}
    try:
        k8s = K8sClient()
        with trace.span("k8s_discovery"):
            capability_model = ClusterCapabilityModel.from_k8s(k8s)
        with trace.span("k8s_list_namespaces"):
            namespaces = k8s.list_any("Namespace", namespace=None, limit=100)
        with trace.span("k8s_list_pods"):
            pods = k8s.list_any("Pod", namespace="*", limit=200)
        events_check = {"ok": True, "rbac_denied": False, "error": None}
        logs_check = {"ok": True, "rbac_denied": False, "error": None}
        try:
            with trace.span("k8s_list_events"):
                _ = k8s.list_any("Event", namespace="*", limit=50)
        except ApiException as exc:
            events_check["ok"] = False
            events_check["rbac_denied"] = getattr(exc, "status", None) == 403
            events_check["error"] = str(exc)
        except Exception as exc:
            events_check["ok"] = False
            events_check["error"] = str(exc)

        try:
            if pods:
                pod_meta = (pods[0] or {}).get("metadata") or {}
                pod_name = pod_meta.get("name")
                pod_ns = pod_meta.get("namespace")
                if pod_name and pod_ns:
                    with trace.span("k8s_logs_probe"):
                        _ = k8s.get_pod_logs_tail(namespace=pod_ns, pod=pod_name, lines=1)
        except ApiException as exc:
            logs_check["ok"] = False
            logs_check["rbac_denied"] = getattr(exc, "status", None) == 403
            logs_check["error"] = str(exc)
        except Exception as exc:
            logs_check["ok"] = False
            logs_check["error"] = str(exc)

        provider = selector_provider()
        selector_health_timeout = max(min(float(settings.llm_selector_health_timeout_seconds), 8.0), 0.2)
        with trace.span("selector_health"):
            selector_health = check_llm_health(
                provider,
                timeout_s=selector_health_timeout,
                budget_ms=settings.llm_budget_ms,
            )

        rewrite = rewrite_provider()
        rewrite_health_timeout = max(min(float(settings.llm_rewrite_health_timeout_seconds), 8.0), 0.2)
        with trace.span("rewrite_health"):
            rewrite_health = check_llm_health(
                rewrite,
                timeout_s=rewrite_health_timeout,
                budget_ms=min(settings.llm_budget_ms, 2000),
            )

        with trace.span("memory_check"):
            memory_status = memory_readiness(trace=trace)
        memory_probe = {"ok": memory_status.ready, "error": memory_status.error}
        if memory_status.ready:
            with trace.span("memory_probe_search"):
                hits, mem_status = search_memory(
                    query_text="health check",
                    filters=None,
                    time_window="7d",
                    top_k=1,
                    trace=trace,
                )
            memory_probe = {
                "ok": mem_status.ready,
                "hits": len(hits),
                "error": mem_status.error,
            }

        timing = trace.to_dict(include_annotations=False).get("timing_ms", {})
        ranked = sorted(timing.items(), key=lambda kv: kv[1], reverse=True)
        report["checks"] = {
            "discovery": {"api_resources": len(capability_model.api_resources), "ms": timing.get("k8s_discovery", 0)},
            "list_namespaces": {"count": len(namespaces), "ms": timing.get("k8s_list_namespaces", 0)},
            "list_pods": {"count": len(pods), "ms": timing.get("k8s_list_pods", 0)},
            "events_access": events_check,
            "logs_access": logs_check,
            "selector_llm_health": selector_health,
            "rewrite_llm_health": rewrite_health,
            "semantic_memory_health": memory_status.model_dump(),
            "semantic_memory_probe": memory_probe,
        }
        report["top_latency_causes"] = [{"stage": k, "ms": v} for k, v in ranked[:5]]
        report["trace"] = trace.to_dict(include_annotations=True)
        report["error"] = None
        return report
    except Exception as exc:  # pragma: no cover
        trace.annotate("error", str(exc))
        return {
            "error": str(exc),
            "checks": report["checks"],
            "top_latency_causes": report["top_latency_causes"],
            "trace": trace.to_dict(include_annotations=True),
        }

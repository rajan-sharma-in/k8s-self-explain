from __future__ import annotations

import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

k8s_client_stub = types.SimpleNamespace(ApiException=Exception)
k8s_config_stub = types.SimpleNamespace(
    load_incluster_config=lambda: None,
    load_kube_config=lambda context=None: None,
    list_kube_config_contexts=lambda: ([], {"name": "test"}),
    ConfigException=Exception,
)
k8s_module = types.SimpleNamespace(client=k8s_client_stub, config=k8s_config_stub)
sys.modules.setdefault("kubernetes", k8s_module)
sys.modules.setdefault("kubernetes.client", k8s_client_stub)
sys.modules.setdefault("kubernetes.config", k8s_config_stub)

from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.catalog import CatalogSnapshot
from brain.llm_selector import SelectionTrace
from brain.memory.schema import MemoryHit, MemoryStatus
from brain.pipeline import run


class _FakeK8s:
    def __init__(self):
        self.context = SimpleNamespace(name="test")



def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Event", plural="events", namespaced=True, verbs=["get", "list"]),
    ]
    return ClusterCapabilityModel(
        cluster_context="test",
        discovered_at=0.0,
        api_resources=rows,
        crds=[],
        kind_aliases=ClusterCapabilityModel._build_aliases(rows, []),
        kind_to_resource={r.kind.lower(): r for r in rows},
        kind_to_crd={},
    )


class PipelineSemanticTests(unittest.TestCase):
    def setUp(self):
        self.cap = _capability()
        self.catalog = CatalogSnapshot(
            namespaces=["default"],
            counts_by_kind={},
            ingressclasses=[],
            loadbalancer_services=[],
            timestamp=0.0,
            cluster_context="test",
        )

    def test_semantic_search_template_executes(self):
        selection = SelectionTrace(
            mode="llm",
            template_id="SEMANTIC_SEARCH",
            confidence=0.9,
            params={"query_text": "crashloop in demo-c", "time_window": "7d", "top_k": 2},
            assumptions=[],
            missing_inputs=[],
            llm_error=None,
            latency_ms=12,
            reason="unit-test",
        )
        hit = MemoryHit(
            doc_id="doc-1",
            score=0.82,
            ts=1700000000000,
            kind="Pod",
            namespace="demo-c",
            name="broken-c",
            doc_type="Event",
            text="CrashLoopBackOff observed for broken-c",
            tags=["kind=Pod"],
            source="k8s:events",
            payload={"fingerprint": "abc"},
        )
        ready = MemoryStatus(
            enabled=True,
            ready=True,
            embeddings_provider="openai",
            qdrant_url="http://qdrant",
            collection="docs",
            expected_dim=1536,
            qdrant_reachable=True,
            collection_exists=True,
        )

        with mock.patch("brain.pipeline.select_template", return_value=selection), mock.patch(
            "brain.executor.memory_readiness", return_value=ready
        ), mock.patch("brain.executor.search_memory", return_value=([hit], ready)):
            result = run(
                "search memory for crashloop in demo-c",
                k8s=_FakeK8s(),
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )

        self.assertEqual(result["selection"]["mode"], "llm")
        self.assertEqual(result["plan"].template_id, "SEMANTIC_SEARCH")
        self.assertTrue(any(ev.get("type") == "memory_hit" for ev in result["execution"].all_evidence))
        self.assertIn("memory", result["final"].claim.lower())

    def test_memory_not_ready_reports_gap(self):
        selection = SelectionTrace(
            mode="fallback",
            template_id="SEMANTIC_SEARCH",
            confidence=0.4,
            params={"query_text": "search memory crashloop", "time_window": "7d", "top_k": 2},
            assumptions=[],
            missing_inputs=[],
            llm_error="timeout",
            latency_ms=10,
            reason="fallback",
        )
        not_ready = MemoryStatus(
            enabled=True,
            ready=False,
            embeddings_provider="none",
            qdrant_url="http://qdrant",
            collection="docs",
            expected_dim=0,
            error="embeddings provider not configured",
        )

        with mock.patch("brain.pipeline.select_template", return_value=selection), mock.patch(
            "brain.executor.memory_readiness", return_value=not_ready
        ):
            result = run(
                "search memory for crashloop",
                k8s=_FakeK8s(),
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )

        gaps = result["execution"].all_gaps
        self.assertTrue(any(g.get("code") == "MEMORY_NOT_READY" for g in gaps))
        self.assertIn("not ready", result["final"].claim.lower())


if __name__ == "__main__":
    unittest.main()


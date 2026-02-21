from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.catalog import CatalogSnapshot
from brain.config import settings
from brain.memory.schema import MemoryHit, MemoryStatus
from brain.pipeline import run


def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Event", plural="events", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Namespace", plural="namespaces", namespaced=False, verbs=["get", "list"]),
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


class _FakeK8s:
    def __init__(self):
        self.context = SimpleNamespace(name="test")

    def list_any(self, kind_ref, namespace="*", label_selector=None, field_selector=None, limit=None):
        del label_selector
        token = str(kind_ref).split("/")[-1].lower()
        if token in {"pod", "pods"}:
            pods = [{"metadata": {"name": "demo-a", "namespace": "default", "uid": "p1"}, "status": {"phase": "Running"}}]
            if field_selector == "metadata.name=demo-a":
                return pods
            return pods[: limit or len(pods)]
        if token in {"event", "events"}:
            return []
        if token in {"namespace", "namespaces"}:
            return [{"metadata": {"name": "default", "uid": "n1"}}]
        return []

    def get_any(self, kind_ref, name, namespace=None):
        del kind_ref
        if name == "demo-a":
            return {"metadata": {"name": "demo-a", "namespace": namespace or "default", "uid": "p1"}, "status": {"phase": "Running"}}
        raise RuntimeError("not found")

    def get_events_for_uid(self, uid, namespace=None, limit=20):
        del uid, namespace, limit
        return []

    def get_pod_logs_tail(self, namespace, pod, container=None, lines=80):
        del namespace, pod, container, lines
        return "sample log"


class PipelineSemanticTriggerTests(unittest.TestCase):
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
        self._old_selector = settings.llm_selector_provider
        self._old_memory_enabled = settings.memory_enabled
        settings.llm_selector_provider = "none"
        settings.memory_enabled = True

    def tearDown(self):
        settings.llm_selector_provider = self._old_selector
        settings.memory_enabled = self._old_memory_enabled

    def test_logs_input_triggers_memory_search_when_ready(self):
        ready = MemoryStatus(
            enabled=True,
            ready=True,
            embeddings_provider="local_http",
            qdrant_url="http://qdrant",
            collection="docs",
            expected_dim=384,
            qdrant_reachable=True,
            collection_exists=True,
        )
        hit = MemoryHit(
            doc_id="doc-1",
            score=0.8,
            ts=1700000000000,
            kind="Pod",
            namespace="default",
            name="demo-a",
            doc_type="Event",
            text="previous FailedScheduling incident",
            tags=[],
            source="semantic_memory",
            payload={},
        )
        q = "2026-02-19T10:12:30Z Warning FailedScheduling pod/demo-a insufficient memory. why this happening?"
        with mock.patch("brain.executor.memory_readiness", return_value=ready), mock.patch(
            "brain.executor.search_memory", return_value=([hit], ready)
        ):
            result = run(q, k8s=_FakeK8s(), capability_model=self.cap, catalog_snapshot=self.catalog)
        self.assertIn(result["plan"].template_id, {"LOG_EXPLAIN", "LOG_VALIDATE_POD"})
        self.assertTrue(any(ev.get("type") == "memory_hit" for ev in result["execution"].all_evidence))

    def test_logs_input_returns_memory_not_ready_gap(self):
        not_ready = MemoryStatus(
            enabled=True,
            ready=False,
            embeddings_provider="none",
            qdrant_url="http://qdrant",
            collection="docs",
            expected_dim=0,
            error="embeddings provider not configured",
        )
        q = "Warning FailedScheduling pod/demo-a insufficient memory. why this happening?"
        with mock.patch("brain.executor.memory_readiness", return_value=not_ready):
            result = run(q, k8s=_FakeK8s(), capability_model=self.cap, catalog_snapshot=self.catalog)
        self.assertIn(result["plan"].template_id, {"LOG_EXPLAIN", "LOG_VALIDATE_POD"})
        self.assertTrue(any(g.get("code") == "MEMORY_NOT_READY" for g in result["execution"].all_gaps))

    def test_logs_input_without_memory_enabled_skips_semantic_steps(self):
        old_memory = settings.memory_enabled
        settings.memory_enabled = False
        q = "Warning FailedScheduling pod/demo-a insufficient memory. why this happening?"
        try:
            with mock.patch("brain.executor.memory_readiness") as memory_status:
                result = run(q, k8s=_FakeK8s(), capability_model=self.cap, catalog_snapshot=self.catalog)
        finally:
            settings.memory_enabled = old_memory
        self.assertIn(result["plan"].template_id, {"LOG_EXPLAIN", "LOG_VALIDATE_POD"})
        self.assertFalse(any(step.step_type.value.startswith("MEMORY_") for step in result["plan"].steps))
        memory_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()

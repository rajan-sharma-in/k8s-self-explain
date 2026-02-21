from __future__ import annotations

import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

# Minimal kubernetes stubs for unit testing.
class DummyApiException(Exception):
    def __init__(self, status=None, reason=None):
        super().__init__(reason or "")
        self.status = status
        self.reason = reason
        self.body = '{"message":"forbidden"}' if status == 403 else None


k8s_client_stub = types.SimpleNamespace(ApiException=DummyApiException)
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

from brain.capabilities_report import build_capabilities_snapshot
from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.catalog import CatalogSnapshot
from brain.config import settings
from brain.llm_selector import select_template
from brain.pipeline import run


def _capability(kinds: list[str]) -> ClusterCapabilityModel:
    plural_map = {
        "Pod": "pods",
        "Namespace": "namespaces",
        "Ingress": "ingresses",
        "IngressClass": "ingressclasses",
        "Service": "services",
        "Secret": "secrets",
        "Event": "events",
    }
    group_map = {"Ingress": "networking.k8s.io", "IngressClass": "networking.k8s.io"}
    resources = [
        ApiResourceCapability(
            group=group_map.get(kind, ""),
            version="v1",
            kind=kind,
            plural=plural_map.get(kind, f"{kind.lower()}s"),
            namespaced=kind not in {"Namespace", "IngressClass", "Node", "StorageClass", "PersistentVolume"},
            verbs=["get", "list", "watch"],
        )
        for kind in kinds
    ]
    return ClusterCapabilityModel(
        cluster_context="test",
        discovered_at=0.0,
        api_resources=resources,
        crds=[],
        kind_aliases=ClusterCapabilityModel._build_aliases(resources, []),
        kind_to_resource={r.kind.lower(): r for r in resources},
        kind_to_crd={},
    )


def _catalog() -> CatalogSnapshot:
    return CatalogSnapshot(
        namespaces=["default", "demo-a", "demo-b"],
        counts_by_kind={},
        ingressclasses=[],
        loadbalancer_services=[],
        timestamp=0.0,
        cluster_context="test",
    )


class FakeK8s:
    def __init__(self, data=None):
        self.context = SimpleNamespace(name="test")
        self.data = data or {}

    def _canon(self, kind_ref: str) -> str:
        token = kind_ref.split("/")[-1].lower()
        if token.endswith("s"):
            if token == "namespaces":
                return "namespace"
            return token[:-1]
        return token

    def list_any(self, kind_ref, namespace="*", label_selector=None, field_selector=None, limit=None):
        del label_selector
        kind = self._canon(kind_ref)
        items = list(self.data.get(kind, []))
        if namespace not in (None, "*"):
            items = [i for i in items if (i.get("metadata") or {}).get("namespace") == namespace]
        if field_selector and field_selector.startswith("metadata.name="):
            name = field_selector.split("=", 1)[1]
            items = [i for i in items if (i.get("metadata") or {}).get("name") == name]
        if limit is not None:
            return items[: int(limit)]
        return items

    def get_any(self, kind_ref, name, namespace=None):
        kind = self._canon(kind_ref)
        for item in self.list_any(kind_ref, namespace=namespace):
            if (item.get("metadata") or {}).get("name") == name:
                return item
        raise DummyApiException(status=404, reason="Not Found")

    def get_events_for_uid(self, uid, namespace=None, limit=20):
        del uid, namespace, limit
        return []

    def get_pod_logs_tail(self, namespace, pod, container=None, lines=80):
        del namespace, pod, container, lines
        return "mock log line"


class LlmFirstPipelineTests(unittest.TestCase):
    def setUp(self):
        self.cap = _capability(["Pod", "Namespace", "Service", "Secret", "Event", "Ingress"])
        self.catalog = _catalog()
        self._old_rewrite_provider = settings.llm_rewrite_provider
        settings.llm_rewrite_provider = "none"
        self.k8s = FakeK8s(
            data={
                "namespace": [
                    {"metadata": {"name": "default", "uid": "n1"}},
                    {"metadata": {"name": "demo-a", "uid": "n2"}},
                    {"metadata": {"name": "demo-b", "uid": "n3"}},
                ],
                "secret": [
                    {
                        "metadata": {"name": "demo-secret", "namespace": "default", "uid": "s1"},
                        "data": {"password": "supersecretvalue"},
                    }
                ],
                "pod": [
                    {
                        "metadata": {"name": "api-ok", "namespace": "default", "uid": "p1"},
                        "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}]},
                    },
                    {
                        "metadata": {"name": "api-crash", "namespace": "default", "uid": "p2"},
                        "status": {
                            "phase": "Running",
                            "conditions": [{"type": "Ready", "status": "False"}],
                            "containerStatuses": [{"state": {"waiting": {"reason": "CrashLoopBackOff"}}}],
                        },
                    },
                    {
                        "metadata": {"name": "api-pending", "namespace": "demo-a", "uid": "p3"},
                        "status": {"phase": "Pending", "conditions": [{"type": "Ready", "status": "False"}]},
                    },
                ],
                "service": [
                    {"metadata": {"name": "web", "namespace": "default", "uid": "sv1"}},
                    {"metadata": {"name": "api", "namespace": "demo-a", "uid": "sv2"}},
                ],
                "endpointslice": [
                    {"metadata": {"name": "api-abc", "namespace": "demo-a", "uid": "ep1"}}
                ],
            }
        )

    def tearDown(self):
        settings.llm_rewrite_provider = self._old_rewrite_provider

    def test_llm_first_used_when_configured(self):
        old_provider = settings.llm_selector_provider
        old_endpoint = settings.llm_selector_endpoint
        old_model = settings.llm_selector_model
        settings.llm_selector_provider = "ollama"
        settings.llm_selector_endpoint = "http://fake-llm"
        settings.llm_selector_model = "fake-model"

        class _FakeProvider:
            name = "ollama"
            endpoint = "http://fake-llm"
            model = "fake-model"
            configured = True

            def generate_json(self, *, schema, prompt, timeout_s):
                del schema, prompt, timeout_s
                return {
                    "template_id": "COUNT_RESOURCE",
                    "confidence": 0.92,
                    "params": {"kind_ref": "Namespace", "scope": "cluster", "namespace": None},
                    "assumptions": ["explicit count request"],
                    "missing_inputs": [],
                    "routing": {"mode": "llm", "reason": "high confidence"},
                }

        try:
            with mock.patch(
                "brain.llm_selector.selector_provider",
                return_value=_FakeProvider(),
            ), mock.patch("brain.llm_selector.check_llm_health", return_value={"ok": True, "latency_ms": 20, "error": None}), mock.patch(
                "brain.llm_selector.extract_objective",
                side_effect=AssertionError("fallback should not run"),
            ):
                result = run(
                    "tell me about cluster",
                    k8s=self.k8s,
                    capability_model=self.cap,
                    catalog_snapshot=self.catalog,
                )
        finally:
            settings.llm_selector_provider = old_provider
            settings.llm_selector_endpoint = old_endpoint
            settings.llm_selector_model = old_model

        self.assertEqual(result["selection"]["mode"], "llm")
        self.assertEqual(result["selection"]["template_id"], "COUNT_RESOURCE")
        self.assertEqual(result["plan"].planner_mode, "llm")
        self.assertTrue(result["final"].claim)

    def test_fallback_when_llm_missing(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "how many namespace we have ?",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(result["selection"]["mode"], "fallback")
        self.assertIsNone(result["objective"].scope.namespace)
        self.assertTrue(all("-n we" not in cmd for cmd in result["final"].verify_commands))

    def test_namespace_not_extracted_from_we(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            selection = select_template("how many namespace we have?", self.cap, self.catalog)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertIsNone(selection.params.get("namespace"))

    def test_count_query_with_error_word_prefers_count_not_diagnose(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            selection = select_template("how many pods in error stage ?", self.cap, self.catalog)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertEqual(selection.template_id, "COUNT_RESOURCE")

    def test_secret_policy_no_values_exposed(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "do we any secrets ?",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        evidence_text = "\n".join(str(ev.get("content") or "") for ev in result["execution"].all_evidence)
        self.assertNotIn("supersecretvalue", evidence_text)
        self.assertNotIn("password", evidence_text)
        self.assertIn(result["final"].lane, {"EXISTS", "LIST"})

    def test_count_plus_names_prefers_list_template_in_fallback(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            selection = select_template(
                "how many namespace we have and what are the names of namespace",
                self.cap,
                self.catalog,
            )
            result = run(
                "how many namespace we have and what are the names of namespace",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.template_id, "LIST_RESOURCE")
        self.assertEqual(result["selection"]["template_id"], "LIST_RESOURCE")
        self.assertIn("Listed", result["final"].claim)

    def test_capabilities_snapshot_contains_llm_status(self):
        snapshot = build_capabilities_snapshot(k8s=self.k8s, capability_model=self.cap)
        self.assertIn("llm_status", snapshot)
        self.assertIn("template_selector", snapshot["llm_status"])
        self.assertIn("explainer", snapshot["llm_status"])

    def test_describe_node_memory_reports_metrics_gap(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        node_cap = _capability(["Node", "Event", "Pod", "Namespace"])
        node_k8s = FakeK8s(
            data={
                "node": [
                    {"metadata": {"name": "n1", "uid": "u1"}},
                    {"metadata": {"name": "n2", "uid": "u2"}},
                ]
            }
        )
        try:
            result = run(
                "what ram is consumed by the nodes",
                k8s=node_k8s,
                capability_model=node_cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        self.assertIn("Node memory consumption is not available", result["final"].claim)
        self.assertTrue(any("Metrics API" in m for m in result["final"].missing_context))
        self.assertIn("kubectl top nodes", result["final"].verify_commands)
        self.assertIn("kubectl get node", result["final"].verify_commands)
        self.assertTrue(all("-A" not in c for c in result["final"].verify_commands if "kubectl get node" in c))

    def test_bad_pods_count_query_routes_and_returns_breakdown(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "how many pods in error stage ?",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        selection = result["selection"]
        self.assertEqual(selection["mode"], "fallback")
        self.assertEqual(selection["template_id"], "COUNT_RESOURCE")
        self.assertTrue(bool(((selection.get("params") or {}).get("extras") or {}).get("bad_pods")))
        self.assertIn("error stage", result["final"].claim.lower())
        self.assertNotIn("insufficient evidence", result["final"].claim.lower())
        self.assertTrue(any("kubectl get pods" in cmd for cmd in result["final"].verify_commands))

    def test_pods_failing_phrase_routes_to_health_summary_count(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "pods failing",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        selection = result["selection"]
        self.assertEqual(selection["mode"], "fallback")
        self.assertEqual(selection["template_id"], "COUNT_RESOURCE")
        self.assertTrue(bool(((selection.get("params") or {}).get("extras") or {}).get("bad_pods")))
        self.assertIn("error stage", result["final"].claim.lower())
        self.assertNotIn("insufficient evidence", result["final"].claim.lower())

    def test_services_error_stage_routes_to_services_without_endpoints(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "how many services in error stage ?",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        selection = result["selection"]
        self.assertEqual(selection["mode"], "fallback")
        self.assertEqual(selection["template_id"], "SERVICES_WITHOUT_ENDPOINTS")
        self.assertNotEqual(selection["template_id"], "COUNT_RESOURCE")

    def test_services_failing_routes_to_services_without_endpoints(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            result = run(
                "services failing",
                k8s=self.k8s,
                capability_model=self.cap,
                catalog_snapshot=self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        selection = result["selection"]
        self.assertEqual(selection["template_id"], "SERVICES_WITHOUT_ENDPOINTS")


if __name__ == "__main__":
    unittest.main()

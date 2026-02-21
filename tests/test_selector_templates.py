from __future__ import annotations

import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock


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

from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.catalog import CatalogSnapshot
from brain.config import settings
from brain.llm_selector import select_template
from brain.pipeline import run
from brain.planner import STEP_TYPE_WHITELIST, compile_template, objective_from_template
from brain.templates import template_ids


def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="", version="v1", kind="Service", plural="services", namespaced=True, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="", version="v1", kind="Namespace", plural="namespaces", namespaced=False, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="apps", version="v1", kind="Deployment", plural="deployments", namespaced=True, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="networking.k8s.io", version="v1", kind="Ingress", plural="ingresses", namespaced=True, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="", version="v1", kind="Event", plural="events", namespaced=True, verbs=["get", "list", "watch"]),
        ApiResourceCapability(group="", version="v1", kind="Secret", plural="secrets", namespaced=True, verbs=["get", "list", "watch"]),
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


class _FakeProvider:
    name = "mock"
    endpoint = "http://mock"
    model = "mock-model"
    configured = True

    def __init__(self, payload):
        self.payload = payload
        self.called = False

    def generate_json(self, *, schema, prompt, timeout_s):
        del schema, prompt, timeout_s
        self.called = True
        return self.payload

    def generate_text(self, *, prompt, timeout_s):
        del prompt, timeout_s
        return "rewritten"


class _FakeK8s:
    def __init__(self):
        self.context = SimpleNamespace(name="test")

    def list_any(self, kind_ref, namespace="*", label_selector=None, field_selector=None, limit=None):
        del label_selector, field_selector
        token = str(kind_ref).split("/")[-1].lower()
        if token in {"namespace", "namespaces"}:
            items = [
                {"metadata": {"name": "default", "uid": "n1"}},
                {"metadata": {"name": "demo-a", "uid": "n2"}},
            ]
        else:
            items = []
        if limit is not None:
            return items[: int(limit)]
        return items

    def get_any(self, kind_ref, name, namespace=None):
        del kind_ref, name, namespace
        raise DummyApiException(status=404, reason="Not Found")

    def get_events_for_uid(self, uid, namespace=None, limit=20):
        del uid, namespace, limit
        return []

    def get_pod_logs_tail(self, namespace, pod, container=None, lines=80):
        del namespace, pod, container, lines
        return "log"


class SelectorTemplateTests(unittest.TestCase):
    def setUp(self):
        self.cap = _capability()
        self._old_rewrite_provider = settings.llm_rewrite_provider
        settings.llm_rewrite_provider = "none"
        self.catalog = CatalogSnapshot(
            namespaces=["default", "demo-a"],
            counts_by_kind={},
            ingressclasses=[],
            loadbalancer_services=[],
            timestamp=0.0,
            cluster_context="test",
        )

    def tearDown(self):
        settings.llm_rewrite_provider = self._old_rewrite_provider

    def test_selector_schema_validation_failure_falls_back(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "ollama"
        provider = _FakeProvider(
            {
                "template_id": "NOT_A_TEMPLATE",
                "confidence": 0.91,
                "params": {"kind_ref": "Namespace"},
                "assumptions": [],
                "missing_inputs": [],
                "routing": {"mode": "llm", "reason": "bad"},
            }
        )
        try:
            with mock.patch("brain.llm_selector.selector_provider", return_value=provider), mock.patch(
                "brain.llm_selector.check_llm_health", return_value={"ok": True, "latency_ms": 10, "error": None}
            ):
                selection = select_template("how many namespaces", self.cap, None)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertIn("invalid template_id", str(selection.llm_error))

    def test_health_gate_skips_selector_when_unhealthy(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "ollama"
        provider = _FakeProvider(
            {
                "template_id": "COUNT_RESOURCE",
                "confidence": 0.99,
                "params": {"kind_ref": "Namespace"},
                "assumptions": [],
                "missing_inputs": [],
                "routing": {"mode": "llm", "reason": "ok"},
            }
        )
        try:
            with mock.patch("brain.llm_selector.selector_provider", return_value=provider), mock.patch(
                "brain.llm_selector.check_llm_health", return_value={"ok": False, "latency_ms": 5000, "error": "timeout"}
            ):
                selection = select_template("how many namespaces", self.cap, None)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertFalse(provider.called)
        self.assertIn("timeout", str(selection.llm_error))

    def test_template_compile_only_whitelisted_steps(self):
        semantic_defaults = {
            "SEMANTIC_SEARCH": {"query_text": "search memory for crashloop", "time_window": "7d", "top_k": 3},
            "SIMILAR_INCIDENTS": {"incident_text": "crashloop image pull", "time_window": "7d", "top_k": 3},
            "WHAT_CHANGED_RESOURCE": {"kind_ref": "Deployment", "name": "hello-a", "time_window": "1d", "last_n": 2},
            "NAMESPACES_WITHOUT_PODS": {"scope": "*"},
            "SERVICES_WITHOUT_ENDPOINTS": {"scope": "*"},
            "PODS_WITH_ANNOTATION": {"annotation_key": "app", "annotation_value": "web", "scope": "*"},
            "LOG_EXPLAIN": {"raw_input": "error crashloop pod/demo-a", "kind_ref": "Pod"},
            "LOG_VALIDATE_POD": {"raw_input": "error crashloop pod/demo-a", "kind_ref": "Pod", "name": "demo-a"},
        }
        for template_id in template_ids():
            with self.subTest(template_id=template_id):
                params = {"kind_ref": "Pod", "scope": "*"}
                if template_id in {"CAPABILITIES_REPORT", "RBAC_DENIED_HELP", "HOWTO_GENERIC"}:
                    params = {"scope": "cluster"}
                if template_id == "DIFF_RESOURCE":
                    params = {"kind_ref": "Pod", "name": "a", "scope": "*"}
                if template_id in semantic_defaults:
                    params = semantic_defaults[template_id]
                objective = objective_from_template("question", template_id, params, self.cap)
                plan = compile_template(template_id, params, self.cap, objective=objective)
                self.assertTrue(plan.steps)
                self.assertTrue(all(step.step_type.value in STEP_TYPE_WHITELIST for step in plan.steps))

    def test_pipeline_end_to_end_selection_modes(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "ollama"
        fast_provider = _FakeProvider(
            {
                "template_id": "COUNT_RESOURCE",
                "confidence": 0.9,
                "params": {"kind_ref": "Namespace", "scope": "cluster"},
                "assumptions": ["test"],
                "missing_inputs": [],
                "routing": {"mode": "llm", "reason": "test"},
            }
        )
        try:
            with mock.patch("brain.llm_selector.selector_provider", return_value=fast_provider), mock.patch(
                "brain.llm_selector.check_llm_health", return_value={"ok": True, "latency_ms": 15, "error": None}
            ):
                llm_result = run(
                    "tell me about cluster",
                    k8s=_FakeK8s(),
                    capability_model=self.cap,
                    catalog_snapshot=self.catalog,
                )

            with mock.patch("brain.llm_selector.selector_provider", return_value=fast_provider), mock.patch(
                "brain.llm_selector.check_llm_health", return_value={"ok": False, "latency_ms": 2200, "error": "slow"}
            ):
                fallback_result = run(
                    "tell me about cluster",
                    k8s=_FakeK8s(),
                    capability_model=self.cap,
                    catalog_snapshot=self.catalog,
                )
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(llm_result["selection"]["mode"], "llm")
        self.assertEqual(fallback_result["selection"]["mode"], "fallback")
        self.assertIn("selector_health", fallback_result["timing_ms"])
        self.assertIn("executor_list", llm_result["timing_ms"])

    def test_fallback_handles_namespace_without_pods_relation(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            selection = select_template("do we have any namespace that does not have pods ?", self.cap, self.catalog)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertEqual(selection.template_id, "NAMESPACES_WITHOUT_PODS")

    def test_logs_input_prefers_log_template_in_fallback(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "none"
        try:
            selection = select_template(
                "2026-02-19T10:12:30Z ERROR FailedScheduling pod/demo-a insufficient memory. why this happening?",
                self.cap,
                self.catalog,
            )
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "fallback")
        self.assertIn(selection.template_id, {"LOG_EXPLAIN", "LOG_VALIDATE_POD"})

    def test_yes_no_question_repaired_to_exists(self):
        old_provider = settings.llm_selector_provider
        settings.llm_selector_provider = "ollama"
        provider = _FakeProvider(
            {
                "template_id": "DESCRIBE_RESOURCE",
                "confidence": 0.95,
                "params": {"kind_ref": "Secret", "scope": "*"},
                "assumptions": [],
                "missing_inputs": [],
                "routing": {"mode": "llm", "reason": "bad classify"},
            }
        )
        try:
            with mock.patch("brain.llm_selector.selector_provider", return_value=provider), mock.patch(
                "brain.llm_selector.check_llm_health", return_value={"ok": True, "latency_ms": 10, "error": None}
            ):
                selection = select_template("do we have any secrets?", self.cap, self.catalog)
        finally:
            settings.llm_selector_provider = old_provider

        self.assertEqual(selection.mode, "llm")
        self.assertEqual(selection.template_id, "EXISTS_RESOURCE")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import sys
import types
import unittest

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
from brain.planner import StepType, compile_template, objective_from_template
from brain.templates import template_ids


def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Event", plural="events", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="apps", version="v1", kind="Deployment", plural="deployments", namespaced=True, verbs=["get", "list"]),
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


class SemanticTemplateTests(unittest.TestCase):
    def test_registry_contains_semantic_templates(self):
        ids = set(template_ids())
        self.assertIn("SEMANTIC_SEARCH", ids)
        self.assertIn("SIMILAR_INCIDENTS", ids)
        self.assertIn("WHAT_CHANGED_RESOURCE", ids)

    def test_compile_semantic_search(self):
        cap = _capability()
        params = {"query_text": "search memory for crashloop", "time_window": "7d", "top_k": 6}
        objective = objective_from_template("search memory", "SEMANTIC_SEARCH", params, cap)
        plan = compile_template("SEMANTIC_SEARCH", params, cap, objective=objective)
        types_ = [s.step_type for s in plan.steps]
        self.assertEqual(types_[0], StepType.MEMORY_CHECK)
        self.assertEqual(types_[1], StepType.MEMORY_SEARCH)

    def test_compile_what_changed_resource(self):
        cap = _capability()
        params = {"kind_ref": "Deployment", "name": "hello-a", "time_window": "1d", "last_n": 2}
        objective = objective_from_template("what changed", "WHAT_CHANGED_RESOURCE", params, cap)
        plan = compile_template("WHAT_CHANGED_RESOURCE", params, cap, objective=objective)
        types_ = [s.step_type for s in plan.steps]
        self.assertIn(StepType.MEMORY_CHECK, types_)
        self.assertIn(StepType.MEMORY_TIMELINE, types_)
        self.assertIn(StepType.DIFF, types_)


if __name__ == "__main__":
    unittest.main()


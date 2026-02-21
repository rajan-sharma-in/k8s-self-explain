from __future__ import annotations

import json
import unittest

from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.composer import compose_answer
from brain.executor import EvidenceBundle, ObjectiveExecutionResult
from brain.objective import Objective, ObjectiveOperation, ObjectiveScope, OutputContract
from brain.planner import StepType, compile_template, objective_from_template


def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Namespace", plural="namespaces", namespaced=False, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="", version="v1", kind="Service", plural="services", namespaced=True, verbs=["get", "list"]),
        ApiResourceCapability(group="discovery.k8s.io", version="v1", kind="EndpointSlice", plural="endpointslices", namespaced=True, verbs=["get", "list"]),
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


class DerivedTemplateTests(unittest.TestCase):
    def test_compile_namespaces_without_pods(self):
        cap = _capability()
        params = {"scope": "*"}
        objective = objective_from_template("namespaces without pods", "NAMESPACES_WITHOUT_PODS", params, cap)
        plan = compile_template("NAMESPACES_WITHOUT_PODS", params, cap, objective=objective)
        types_ = [s.step_type for s in plan.steps]
        self.assertIn(StepType.AGGREGATE, types_)
        agg = [s for s in plan.steps if s.step_type == StepType.AGGREGATE][0]
        self.assertEqual(str(agg.inputs.get("operation")), "SET_DIFF")

    def test_composer_renders_derived_count(self):
        objective = Objective(
            operation=ObjectiveOperation.COUNT,
            target_kinds=["Namespace"],
            scope=ObjectiveScope(namespace=None, name=None, cluster_wide=True),
            constraints={"raw_question": "namespaces without pods"},
            output_contract=OutputContract(),
            question="namespaces without pods",
            normalized_question="namespaces without pods",
        )
        bundle = EvidenceBundle(
            plan_id="p1",
            round_index=1,
            ts=0.0,
            cluster_context="test",
            evidence_items=[
                {
                    "evidence_id": "ev-1",
                    "type": "namespaces_without_pods",
                    "subject": {"kind": "Namespace", "name": "*", "namespace": "*"},
                    "content": json.dumps({"count": 2, "namespaces": ["demo-a", "demo-b"]}),
                    "source": "k8s_api",
                }
            ],
            existence_results=[],
            gaps=[],
            blocked=False,
        )
        result = ObjectiveExecutionResult(
            objective=objective,
            plans=[],
            round_bundles=[bundle],
            reflections=[],
            blocked=False,
        )
        answer = compose_answer(objective, result)
        self.assertIn("without pods", answer.claim.lower())
        self.assertIn("demo-a", answer.claim)


if __name__ == "__main__":
    unittest.main()


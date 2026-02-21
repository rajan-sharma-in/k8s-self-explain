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

from brain.answer import AnswerEngine
from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.catalog import CatalogSnapshot
from brain.diagnose_playbooks import PLAYBOOKS, classify_diagnosis
from brain.executor import EvidenceBundle, execute_plan
from brain.objective import ObjectiveOperation, extract_objective
from brain.planner import StepType, compile_template, objective_from_template
from brain.reflect import reflect_round


def _catalog() -> CatalogSnapshot:
    return CatalogSnapshot(
        namespaces=["default", "demo-a", "demo-b", "demo-c"],
        counts_by_kind={},
        ingressclasses=[],
        loadbalancer_services=[],
        timestamp=0.0,
        cluster_context="test",
    )


def _capability(kinds: list[str]) -> ClusterCapabilityModel:
    resources = []
    plural = {
        "Ingress": "ingresses",
        "Namespace": "namespaces",
        "Service": "services",
        "Pod": "pods",
        "Event": "events",
        "Secret": "secrets",
    }
    group = {"Ingress": "networking.k8s.io"}
    for kind in kinds:
        resources.append(
            ApiResourceCapability(
                group=group.get(kind, ""),
                version="v1",
                kind=kind,
                plural=plural.get(kind, f"{kind.lower()}s"),
                namespaced=kind not in {"Namespace"},
                verbs=["get", "list", "watch"],
            )
        )

    return ClusterCapabilityModel(
        cluster_context="test",
        discovered_at=0.0,
        api_resources=resources,
        crds=[],
        kind_aliases=ClusterCapabilityModel._build_aliases(resources, []),
        kind_to_resource={r.kind.lower(): r for r in resources},
        kind_to_crd={},
    )


class _FakeK8s:
    def __init__(self, items_by_kind=None):
        self.context = SimpleNamespace(name="test")
        self.items_by_kind = items_by_kind or {}

    def _canon(self, kind_ref):
        token = str(kind_ref).split("/")[-1].lower()
        if token.endswith("s"):
            if token == "namespaces":
                return "namespace"
            return token[:-1]
        return token

    def list_any(self, kind_ref, namespace="*", label_selector=None, field_selector=None, limit=None):
        del label_selector
        items = list(self.items_by_kind.get(self._canon(kind_ref), []))
        if namespace not in (None, "*"):
            items = [i for i in items if (i.get("metadata") or {}).get("namespace") == namespace]
        if field_selector and field_selector.startswith("metadata.name="):
            target = field_selector.split("=", 1)[1]
            items = [i for i in items if (i.get("metadata") or {}).get("name") == target]
        if limit is not None:
            return items[: int(limit)]
        return items

    def get_any(self, kind_ref, name, namespace=None):
        for item in self.list_any(kind_ref, namespace=namespace):
            if (item.get("metadata") or {}).get("name") == name:
                return item
        raise DummyApiException(status=404, reason="Not Found")

    def get_events_for_uid(self, uid, namespace=None, limit=20):
        del uid, namespace, limit
        return []

    def get_pod_logs_tail(self, namespace, pod, container=None, lines=120):
        del namespace, pod, container, lines
        return "log"


class PipelineUnitTests(unittest.TestCase):
    def test_objective_extraction_for_required_phrasings(self):
        cap = _capability(["Ingress", "Namespace", "Service", "Pod"])
        cases = [
            ("do we have ingress", ObjectiveOperation.EXISTS, "Ingress", None, None),
            ("how many namespaces", ObjectiveOperation.COUNT, "Namespace", None, None),
            ("list all services in namespace demo-a", ObjectiveOperation.LIST, "Service", "demo-a", None),
            ("why pod pod-x crashing", ObjectiveOperation.DIAGNOSE, "Pod", None, "pod-x"),
        ]
        for q, op, kind, ns, name in cases:
            with self.subTest(question=q):
                obj = extract_objective(q, cap, _catalog())
                self.assertEqual(obj.operation, op)
                self.assertIn(kind, obj.target_kinds)
                self.assertEqual(obj.scope.namespace, ns)
                self.assertEqual(obj.scope.name, name)

    def test_plan_generation_stops_for_unsupported_kind(self):
        cap = _capability(["Pod", "Service", "Event"])
        objective = objective_from_template("do we have ingress", "EXISTS_RESOURCE", {"kind_ref": "Ingress"}, cap)
        plan = compile_template("EXISTS_RESOURCE", {"kind_ref": "Ingress"}, cap, objective=objective, selection_mode="fallback")
        self.assertEqual(plan.steps[0].step_type, StepType.CAP_CHECK)

        bundle = execute_plan(plan, objective, _FakeK8s(), cap, round_index=1)
        self.assertTrue(any(ev.get("type") == "non_existence" for ev in bundle.evidence_items))
        self.assertTrue(any(g.get("code") == "KIND_NOT_SUPPORTED" for g in bundle.gaps))

    def test_plan_generation_list_then_negative_when_supported_but_empty(self):
        cap = _capability(["Ingress", "Event", "Pod"])
        objective = objective_from_template("do we have ingress", "EXISTS_RESOURCE", {"kind_ref": "Ingress"}, cap)
        plan = compile_template("EXISTS_RESOURCE", {"kind_ref": "Ingress"}, cap, objective=objective, selection_mode="fallback")
        self.assertTrue(any(step.step_type == StepType.LIST for step in plan.steps))

        bundle = execute_plan(plan, objective, _FakeK8s(items_by_kind={"ingress": []}), cap, round_index=1)
        self.assertTrue(any(ev.get("type") == "non_existence" for ev in bundle.evidence_items))

    def test_diagnose_playbooks_required_steps_by_class(self):
        evidence_by_class = {
            "ImagePullBackOff": [{"evidence_id": "e1", "type": "event", "subject": {"kind": "Pod"}, "content": "ImagePullBackOff"}],
            "CrashLoopBackOff": [{"evidence_id": "e2", "type": "event", "subject": {"kind": "Pod"}, "content": "CrashLoopBackOff"}],
            "OOMKilled": [{"evidence_id": "e3", "type": "pod_status", "subject": {"kind": "Pod"}, "content": "lastState: OOMKilled"}],
            "ProbeFailed": [{"evidence_id": "e4", "type": "event", "subject": {"kind": "Pod"}, "content": "readiness probe failed"}],
            "MountError": [{"evidence_id": "e5", "type": "event", "subject": {"kind": "Pod"}, "content": "FailedMount unable to attach"}],
            "PermissionDenied": [{"evidence_id": "e6", "type": "pod_logs", "subject": {"kind": "Pod"}, "content": "permission denied"}],
            "PendingScheduling": [{"evidence_id": "e7", "type": "event", "subject": {"kind": "Pod"}, "content": "FailedScheduling 0/3 nodes are available"}],
        }

        for klass, ev in evidence_by_class.items():
            with self.subTest(diagnosis_class=klass):
                gaps = [{"code": "RBAC_DENIED", "message": "forbidden"}] if klass == "PermissionDenied" else []
                match = classify_diagnosis(ev, gaps)
                self.assertEqual(match.diagnosis_class, klass)
                self.assertEqual(set(match.playbook.required_evidence_steps), set(PLAYBOOKS[klass].required_evidence_steps))

    def test_reflect_stops_when_satisfied_or_blocked(self):
        cap = _capability(["Pod", "Event"])
        objective = objective_from_template("do we have pod", "EXISTS_RESOURCE", {"kind_ref": "Pod"}, cap)
        plan = compile_template("EXISTS_RESOURCE", {"kind_ref": "Pod"}, cap, objective=objective, selection_mode="fallback")

        satisfied_bundle = EvidenceBundle(
            plan_id=plan.plan_id,
            round_index=1,
            ts=0.0,
            cluster_context="test",
            evidence_items=[
                {
                    "evidence_id": "ev1",
                    "type": "non_existence",
                    "subject": {"kind": "Pod", "namespace": "*", "name": None},
                    "content": "No Pod resources found in scope *",
                    "non_existence_statement": "No Pod resources found in scope *",
                }
            ],
            existence_results=[],
            gaps=[],
            blocked=False,
        )
        reflection = reflect_round(objective, plan, satisfied_bundle, round_index=1, max_rounds=3)
        self.assertTrue(reflection.objective_satisfied)
        self.assertEqual(reflection.proposed_next_steps, [])

        blocked_bundle = EvidenceBundle(
            plan_id=plan.plan_id,
            round_index=1,
            ts=0.0,
            cluster_context="test",
            evidence_items=[],
            existence_results=[],
            gaps=[{"code": "RBAC_DENIED", "message": "forbidden", "blocking": True}],
            blocked=True,
        )
        blocked_reflection = reflect_round(objective, plan, blocked_bundle, round_index=1, max_rounds=3)
        self.assertFalse(blocked_reflection.objective_satisfied)
        self.assertEqual(blocked_reflection.proposed_next_steps, [])

    def test_legacy_answer_engine_delegates_to_pipeline(self):
        class _DummyModel:
            def __init__(self, payload):
                self.payload = payload

            def model_dump(self):
                return self.payload

        fake_result = {
            "objective": _DummyModel({"operation": "COUNT"}),
            "execution": SimpleNamespace(
                plans=[_DummyModel({"steps": [{"step_type": "LIST"}]})],
                all_evidence=[{"evidence_id": "ev-1", "subject": {"kind": "Pod", "name": "p1", "namespace": "ns"}, "content": "listed", "type": "pod_list"}],
                all_gaps=[],
            ),
            "final": SimpleNamespace(
                claim="Counted 1 Pod resources in scope.",
                evidence_refs=["ev-1"],
                missing_context=[],
                next_steps=[],
                verify_commands=[],
                lane="COUNT",
            ),
            "legacy_intent": "inventory",
        }

        with mock.patch("brain.answer.run", return_value=fake_result):
            resp = AnswerEngine().ask("how many pods")

        self.assertEqual(resp["answer"], "Counted 1 Pod resources in scope.")
        self.assertEqual(resp["legacy_intent"], "inventory")
        self.assertTrue(resp["evidence"])
        self.assertEqual(resp["plan"], ["LIST"])


if __name__ == "__main__":
    unittest.main()

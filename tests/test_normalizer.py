from __future__ import annotations

import unittest

from brain.input_classifier import InputType, classify_input
from brain.normalizer import normalize_query


class NormalizerTests(unittest.TestCase):
    def test_error_stage_maps_to_bad_pod_count(self):
        question = "how many pods in error stage ?"
        cls = classify_input(question)
        nq = normalize_query(question, cls)
        self.assertEqual(nq.intent, "INVENTORY_COUNT")
        self.assertEqual(nq.primary_kind, "Pod")
        self.assertTrue(bool((nq.params.get("extras") or {}).get("bad_pods")))
        self.assertGreaterEqual(nq.confidence, 0.9)
        self.assertEqual(nq.candidate_routes[0].template_id, "COUNT_RESOURCE")

    def test_pods_failing_maps_to_health_summary(self):
        question = "pods failing"
        cls = classify_input(question)
        nq = normalize_query(question, cls)
        self.assertEqual(nq.intent, "INVENTORY_COUNT")
        self.assertTrue(bool((nq.params.get("extras") or {}).get("bad_pods")))

    def test_count_plus_names_prefers_list_with_include_count(self):
        question = "how many namespaces and what are the names"
        cls = classify_input(question)
        nq = normalize_query(question, cls)
        self.assertEqual(nq.intent, "INVENTORY_LIST")
        self.assertEqual(nq.primary_kind, "Namespace")
        self.assertEqual(nq.candidate_routes[0].template_id, "LIST_RESOURCE")
        self.assertTrue(bool((nq.candidate_routes[0].params.get("extras") or {}).get("include_count")))

    def test_logs_map_to_explain_artifact(self):
        text = "2026-02-19T10:12:30Z Warning FailedScheduling pod/demo-a insufficient memory. why this happening?"
        cls = classify_input(text)
        self.assertIn(cls.input_type, {InputType.LOGS, InputType.MIXED, InputType.KUBECTL_OUTPUT})
        nq = normalize_query(text, cls)
        self.assertEqual(nq.intent, "DIAGNOSE")


if __name__ == "__main__":
    unittest.main()

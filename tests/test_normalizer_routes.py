from __future__ import annotations

import unittest

from brain.input_classifier import classify_input
from brain.normalizer import normalize_query


class NormalizerRouteTests(unittest.TestCase):
    def test_pods_error_stage_routes_to_count_bad_pods(self):
        nq = normalize_query("how many pods in error stage ?", classify_input("how many pods in error stage ?"))
        self.assertTrue(nq.deterministic_high_confidence)
        self.assertEqual(nq.candidate_routes[0].template_id, "COUNT_RESOURCE")
        extras = nq.candidate_routes[0].params.get("extras") or {}
        self.assertTrue(bool(extras.get("bad_pods")))

    def test_pods_failing_routes_to_count_bad_pods(self):
        nq = normalize_query("pods failing", classify_input("pods failing"))
        self.assertEqual(nq.candidate_routes[0].template_id, "COUNT_RESOURCE")
        extras = nq.candidate_routes[0].params.get("extras") or {}
        self.assertTrue(bool(extras.get("bad_pods")))

    def test_services_error_stage_top_route_is_derived(self):
        nq = normalize_query("how many services in error stage ?", classify_input("how many services in error stage ?"))
        self.assertEqual(nq.intent, "DERIVED")
        self.assertEqual(nq.candidate_routes[0].template_id, "SERVICES_WITHOUT_ENDPOINTS")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from brain.input_classifier import classify_input
from brain.normalizer import normalize_query


class ContradictionRoutingTests(unittest.TestCase):
    def test_services_error_stage_maps_to_services_without_endpoints(self):
        nq = normalize_query("how many services in error stage ?", classify_input("how many services in error stage ?"))
        self.assertTrue(nq.deterministic_high_confidence)
        self.assertEqual(nq.primary_kind, "Service")
        self.assertEqual(nq.derived_template_id, "SERVICES_WITHOUT_ENDPOINTS")
        self.assertEqual(nq.candidate_routes[0].template_id, "SERVICES_WITHOUT_ENDPOINTS")
        self.assertTrue(any(c.rule_id == "SERVICE_HAS_NO_PHASE" for c in nq.contradictions))

    def test_services_failing_maps_to_services_without_endpoints(self):
        nq = normalize_query("services failing", classify_input("services failing"))
        self.assertEqual(nq.primary_kind, "Service")
        self.assertEqual(nq.candidate_routes[0].template_id, "SERVICES_WITHOUT_ENDPOINTS")
        self.assertNotEqual(nq.candidate_routes[0].template_id, "COUNT_RESOURCE")

    def test_noun_preservation_service_not_switched_to_pod(self):
        nq = normalize_query("service unhealthy", classify_input("service unhealthy"))
        self.assertEqual(nq.primary_kind, "Service")
        self.assertEqual(nq.candidate_routes[0].template_id, "SERVICES_WITHOUT_ENDPOINTS")
        top_params = nq.candidate_routes[0].params
        self.assertNotEqual((top_params.get("kind_ref") or "").lower(), "pod")


if __name__ == "__main__":
    unittest.main()

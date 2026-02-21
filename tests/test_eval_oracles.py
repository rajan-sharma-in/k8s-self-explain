from __future__ import annotations

import unittest

from brain.eval.oracles import compare_answer_to_truth


class EvalOracleCompareTests(unittest.TestCase):
    def test_inventory_count_compare(self):
        ok, diff = compare_answer_to_truth(
            "inventory_count",
            {"count": 9},
            {"count": 9},
        )
        self.assertTrue(ok)
        self.assertEqual(diff["expected_count"], 9)

    def test_services_without_endpoints_compare_fail(self):
        ok, diff = compare_answer_to_truth(
            "services_without_endpoints",
            {"count": 1},
            {"count": 2},
        )
        self.assertFalse(ok)
        self.assertEqual(diff["expected_count"], 2)
        self.assertEqual(diff["actual_count"], 1)


if __name__ == "__main__":
    unittest.main()

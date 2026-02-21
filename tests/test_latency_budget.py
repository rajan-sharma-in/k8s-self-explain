from __future__ import annotations

import time
import unittest
from unittest import mock

from brain.capability_model import ApiResourceCapability, ClusterCapabilityModel
from brain.llm_selector import select_template


def _capability() -> ClusterCapabilityModel:
    rows = [
        ApiResourceCapability(group="", version="v1", kind="Pod", plural="pods", namespaced=True, verbs=["get", "list", "watch"]),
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


class _SlowProvider:
    name = "slow"
    endpoint = "http://slow"
    model = "slow-model"
    configured = True

    def generate_json(self, *, schema, prompt, timeout_s):
        del schema, prompt, timeout_s
        time.sleep(1.5)
        return {
            "template_id": "LIST_RESOURCE",
            "confidence": 0.9,
            "params": {"kind_ref": "Pod", "scope": "*"},
            "assumptions": [],
            "missing_inputs": [],
            "routing": {"mode": "llm", "reason": "slow"},
        }


class LatencyBudgetTests(unittest.TestCase):
    def test_slow_selector_falls_back_under_budget(self):
        cap = _capability()
        started = time.perf_counter()
        with mock.patch("brain.llm_selector.selector_provider", return_value=_SlowProvider()), mock.patch(
            "brain.llm_selector.check_llm_health", return_value={"ok": True, "latency_ms": 800, "error": None}
        ):
            sel = select_template("list pods", cap, budget_ms=50)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self.assertEqual(sel.mode, "fallback")
        self.assertLess(elapsed_ms, 900)


if __name__ == "__main__":
    unittest.main()

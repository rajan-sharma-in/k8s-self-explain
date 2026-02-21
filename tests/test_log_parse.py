from __future__ import annotations

import unittest

from brain.executor import _parse_log_diagnosis


class LogParseTests(unittest.TestCase):
    def test_failed_scheduling_pattern(self):
        text = """
Warning  FailedScheduling  2m  default-scheduler  0/2 nodes are available: 1 Insufficient memory, 1 node(s) had untolerated taint {dedicated: gpu}.
        """.strip()
        payload = _parse_log_diagnosis(text)
        self.assertEqual(payload.get("class"), "FailedScheduling")
        self.assertGreaterEqual(float(payload.get("confidence") or 0.0), 0.8)

    def test_crashloop_pattern(self):
        text = "Back-off restarting failed container in pod payment-api-123"
        payload = _parse_log_diagnosis(text)
        self.assertEqual(payload.get("class"), "CrashLoopBackOff")


if __name__ == "__main__":
    unittest.main()


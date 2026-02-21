from __future__ import annotations

import unittest

from brain.input_classifier import InputType, classify_input


class InputClassifierTests(unittest.TestCase):
    def test_detects_logs(self):
        payload = """
2026-02-19T10:12:30Z ERROR FailedScheduling 0/2 nodes are available: 1 Insufficient memory.
Warning  FailedScheduling  pod/demo-a
        """.strip()
        cls = classify_input(payload)
        self.assertEqual(cls.input_type, InputType.LOGS)
        self.assertTrue(cls.signals.has_timestamp)
        self.assertTrue(cls.signals.has_error_tokens)

    def test_detects_yaml(self):
        payload = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: payment-api
  namespace: demo-aiops
spec:
  replicas: 1
        """.strip()
        cls = classify_input(payload)
        self.assertIn(cls.input_type, {InputType.YAML, InputType.MIXED})
        self.assertEqual(cls.likely_kind, "Deployment")
        self.assertEqual(cls.likely_namespace, "demo-aiops")
        self.assertEqual(cls.likely_name, "payment-api")

    def test_detects_kubectl_output(self):
        payload = """
NAME                    READY   STATUS             RESTARTS   AGE
payment-api-6b5b7b5b    0/1     CrashLoopBackOff   6          10m
        """.strip()
        cls = classify_input(payload)
        self.assertIn(cls.input_type, {InputType.KUBECTL_OUTPUT, InputType.MIXED})
        self.assertTrue(cls.signals.has_kubectl_get_describe)


if __name__ == "__main__":
    unittest.main()


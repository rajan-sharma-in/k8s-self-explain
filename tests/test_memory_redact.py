from __future__ import annotations

import unittest

from brain.memory.normalize import k8s_object_to_memory_doc


class MemoryRedactionTests(unittest.TestCase):
    def test_secret_values_not_in_memory_doc_text(self):
        secret = {
            "kind": "Secret",
            "metadata": {
                "name": "db-secret",
                "namespace": "demo-a",
                "labels": {"app": "demo"},
            },
            "type": "Opaque",
            "data": {"password": "c3VwZXJzZWNyZXQ="},
            "stringData": {"token": "plain-secret"},
        }
        doc = k8s_object_to_memory_doc(
            secret,
            kind="Secret",
            cluster_context="test",
            run_id="run-1",
            source="k8s:snapshot",
        )
        self.assertIsNotNone(doc)
        text = doc.text
        self.assertIn("db-secret", text)
        self.assertNotIn("plain-secret", text)
        self.assertNotIn("c3VwZXJzZWNyZXQ", text)
        self.assertNotIn("password", text)


if __name__ == "__main__":
    unittest.main()


from __future__ import annotations

import json
import unittest
from unittest import mock

from brain.config import settings
from brain.memory.store import QdrantMemoryStore


class _Resp:
    def __init__(self, status_code: int, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def json(self):
        return self._payload


class MemoryStoreTests(unittest.TestCase):
    def test_dim_mismatch_reported(self):
        old_enabled = settings.memory_enabled
        settings.memory_enabled = True
        store = QdrantMemoryStore(url="http://qdrant", collection="docs")

        calls = []

        def _fake_request(method, path, *, timeout_s, **kwargs):
            del kwargs
            calls.append((method, path, timeout_s))
            if path == "/health":
                return _Resp(200, {"status": "ok"})
            if path == "/collections/docs":
                return _Resp(
                    200,
                    {
                        "result": {
                            "config": {
                                "params": {
                                    "vectors": {
                                        "size": 384,
                                        "distance": "Cosine",
                                    }
                                }
                            }
                        }
                    },
                )
            raise AssertionError(f"unexpected call: {method} {path}")

        try:
            with mock.patch.object(store, "_request", side_effect=_fake_request):
                status = store.status(expected_dim=1536, allow_dim_mismatch=False, timeout_s=1.0)
        finally:
            settings.memory_enabled = old_enabled

        self.assertTrue(status.enabled)
        self.assertFalse(status.ready)
        self.assertEqual(status.actual_dim, 384)
        self.assertIn("mismatch", str(status.error).lower())
        self.assertTrue(any(path == "/health" for _, path, _ in calls))


if __name__ == "__main__":
    unittest.main()

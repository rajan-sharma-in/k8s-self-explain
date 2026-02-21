from __future__ import annotations

import os
import time

import pytest

from brain.memory.schema import MemoryDoc, MemoryDocType
from brain.memory.store import QdrantMemoryStore


@pytest.mark.integration
def test_semantic_search_with_qdrant_available():
    qdrant_url = os.getenv("QDRANT_URL")
    if not qdrant_url:
        pytest.skip("QDRANT_URL not set")

    collection = f"docs_test_{int(time.time())}"
    store = QdrantMemoryStore(url=qdrant_url, collection=collection)
    status = store.status(expected_dim=3, allow_dim_mismatch=True, timeout_s=2.0)
    if not status.qdrant_reachable:
        pytest.skip(f"qdrant unreachable: {status.error}")

    docs = [
        MemoryDoc(
            doc_id="doc-a",
            doc_type=MemoryDocType.EVENT,
            kind="Pod",
            namespace="demo-c",
            name="broken-c",
            ts=int(time.time() * 1000),
            cluster_context="test",
            run_id="itest",
            text="CrashLoopBackOff for broken-c",
            fingerprint="a",
            source="k8s:event",
            tags=["kind=Pod", "ns=demo-c"],
        ),
        MemoryDoc(
            doc_id="doc-b",
            doc_type=MemoryDocType.EVENT,
            kind="Pod",
            namespace="demo-c",
            name="broken-c",
            ts=int(time.time() * 1000) - 1000,
            cluster_context="test",
            run_id="itest",
            text="ImagePullBackOff for broken-c",
            fingerprint="b",
            source="k8s:event",
            tags=["kind=Pod", "ns=demo-c"],
        ),
    ]
    vectors = [[0.1, 0.2, 0.3], [0.1, 0.19, 0.31]]
    assert store.upsert(docs, vectors, timeout_s=2.0) == 2

    hits = store.search(query_vector=[0.1, 0.2, 0.3], top_k=2, filters={"namespace": "demo-c"}, since_ts_ms=None, timeout_s=2.0)
    assert len(hits) >= 1


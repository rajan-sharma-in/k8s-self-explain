from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from ..config import settings
from ..k8s_client import K8sClient
from ..trace import TraceRecorder
from .embed import EmbeddingError, build_embeddings_provider
from .normalize import evidence_to_memory_docs, k8s_object_to_memory_doc
from .schema import MemoryDoc
from .store import MemoryStoreError, QdrantMemoryStore


def _upsert_docs(docs: List[MemoryDoc], *, trace: Optional[TraceRecorder] = None) -> int:
    if not docs:
        return 0
    provider = build_embeddings_provider()
    if not provider.configured:
        raise EmbeddingError("embeddings provider not configured")
    store = QdrantMemoryStore()
    status = store.status(
        expected_dim=provider.dimension,
        allow_dim_mismatch=settings.allow_dim_mismatch,
        timeout_s=settings.memory_timeout_s,
    )
    if not status.ready:
        raise MemoryStoreError(status.error or "memory store not ready")

    texts = [doc.text for doc in docs]
    if trace:
        with trace.span("memory_embed"):
            vectors = provider.embed(texts, timeout_s=settings.memory_timeout_s)
        with trace.span("memory_upsert"):
            return store.upsert(docs, vectors, timeout_s=settings.memory_timeout_s)
    vectors = provider.embed(texts, timeout_s=settings.memory_timeout_s)
    return store.upsert(docs, vectors, timeout_s=settings.memory_timeout_s)


def persist_execution_evidence(
    evidence_items: List[Dict],
    *,
    cluster_context: str,
    run_id: str,
    trace: Optional[TraceRecorder] = None,
) -> int:
    docs = evidence_to_memory_docs(
        evidence_items,
        cluster_context=cluster_context,
        run_id=run_id,
        max_docs=settings.max_memory_docs_per_run,
    )
    return _upsert_docs(docs, trace=trace)


def ingest_cluster_snapshot(
    *,
    k8s: K8sClient,
    cluster_context: str,
    run_id: str,
    kinds: Optional[Iterable[str]] = None,
    namespace: Optional[str] = "*",
    limit_per_kind: int = 100,
    trace: Optional[TraceRecorder] = None,
) -> Dict[str, int]:
    kinds_to_pull = list(kinds or ["Namespace", "Pod", "Deployment", "Service", "Event", "ConfigMap", "Secret"])
    docs: List[MemoryDoc] = []
    counts: Dict[str, int] = {}

    for kind in kinds_to_pull:
        items = k8s.list_any(kind, namespace=namespace, limit=limit_per_kind)
        counts[kind] = len(items)
        for row in items:
            doc = k8s_object_to_memory_doc(
                row,
                kind=kind,
                cluster_context=cluster_context,
                run_id=run_id,
                source="k8s:snapshot",
            )
            if doc is not None:
                docs.append(doc)

    upserted = _upsert_docs(docs[: max(settings.max_memory_docs_per_run * 5, 200)], trace=trace)
    counts["upserted"] = upserted
    return counts


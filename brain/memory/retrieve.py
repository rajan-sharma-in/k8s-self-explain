from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from ..trace import TraceRecorder
from .embed import EmbeddingError, build_embeddings_provider
from .schema import MemoryHit, MemoryStatus
from .store import MemoryStoreError, QdrantMemoryStore


def parse_time_window_to_ms(window: Optional[str]) -> Optional[int]:
    token = str(window or "").strip().lower()
    if not token:
        return None
    now_ms = int(time.time() * 1000)
    try:
        if token.endswith("m"):
            return now_ms - int(float(token[:-1]) * 60 * 1000)
        if token.endswith("h"):
            return now_ms - int(float(token[:-1]) * 60 * 60 * 1000)
        if token.endswith("d"):
            return now_ms - int(float(token[:-1]) * 24 * 60 * 60 * 1000)
    except Exception:
        return None
    return None


def memory_readiness(*, trace: Optional[TraceRecorder] = None) -> MemoryStatus:
    provider = build_embeddings_provider()
    if not provider.configured:
        return MemoryStatus(
            enabled=settings.memory_enabled,
            ready=False,
            embeddings_provider=provider.name,
            qdrant_url=settings.qdrant_url,
            collection=settings.qdrant_collection,
            expected_dim=max(provider.dimension, 0),
            error="embeddings provider not configured",
            recommendations=[
                "Set EMBEDDINGS_PROVIDER=openai with OPENAI_API_KEY or EMBEDDINGS_PROVIDER=local_http with EMBEDDING_ENDPOINT.",
            ],
        )

    store = QdrantMemoryStore()
    if trace:
        with trace.span("memory_check"):
            status = store.status(
                expected_dim=provider.dimension,
                allow_dim_mismatch=settings.allow_dim_mismatch,
                timeout_s=settings.memory_timeout_s,
            )
    else:
        status = store.status(
            expected_dim=provider.dimension,
            allow_dim_mismatch=settings.allow_dim_mismatch,
            timeout_s=settings.memory_timeout_s,
        )
    if not status.ready:
        return status

    # Validate embeddings provider with tiny probe.
    try:
        if trace:
            with trace.span("memory_embed"):
                vecs = provider.embed(["memory health probe"], timeout_s=settings.memory_timeout_s)
        else:
            vecs = provider.embed(["memory health probe"], timeout_s=settings.memory_timeout_s)
        if not vecs or not vecs[0]:
            status.ready = False
            status.error = "embedding probe returned empty vector"
    except Exception as exc:
        status.ready = False
        status.error = f"embedding probe failed: {exc}"
        status.recommendations.append("Verify embedding provider endpoint/key and timeout settings.")
    return status


def search_memory(
    *,
    query_text: str,
    filters: Optional[Dict[str, Any]],
    time_window: Optional[str],
    top_k: Optional[int],
    trace: Optional[TraceRecorder] = None,
) -> Tuple[List[MemoryHit], MemoryStatus]:
    status = memory_readiness(trace=trace)
    if not status.ready:
        return [], status
    provider = build_embeddings_provider()
    store = QdrantMemoryStore()

    since_ts = parse_time_window_to_ms(time_window)
    limit = int(top_k or settings.memory_top_k)
    try:
        if trace:
            with trace.span("memory_embed"):
                vector = provider.embed([query_text], timeout_s=settings.memory_timeout_s)[0]
            with trace.span("qdrant_search"):
                hits = store.search(
                    query_vector=vector,
                    top_k=limit,
                    filters=filters,
                    since_ts_ms=since_ts,
                    timeout_s=settings.memory_timeout_s,
                )
        else:
            vector = provider.embed([query_text], timeout_s=settings.memory_timeout_s)[0]
            hits = store.search(
                query_vector=vector,
                top_k=limit,
                filters=filters,
                since_ts_ms=since_ts,
                timeout_s=settings.memory_timeout_s,
            )
        return hits, status
    except (EmbeddingError, MemoryStoreError, IndexError) as exc:
        status.ready = False
        status.error = str(exc)
        return [], status


def timeline_memory(
    *,
    kind: str,
    namespace: Optional[str],
    name: str,
    time_window: Optional[str],
    last_n: int,
    trace: Optional[TraceRecorder] = None,
) -> Tuple[List[MemoryHit], MemoryStatus]:
    status = memory_readiness(trace=trace)
    if not status.ready:
        return [], status
    store = QdrantMemoryStore()
    since_ts = parse_time_window_to_ms(time_window)
    try:
        if trace:
            with trace.span("qdrant_timeline"):
                hits = store.timeline(
                    kind=kind,
                    namespace=namespace,
                    name=name,
                    last_n=last_n,
                    since_ts_ms=since_ts,
                    timeout_s=settings.memory_timeout_s,
                )
        else:
            hits = store.timeline(
                kind=kind,
                namespace=namespace,
                name=name,
                last_n=last_n,
                since_ts_ms=since_ts,
                timeout_s=settings.memory_timeout_s,
            )
        return hits, status
    except MemoryStoreError as exc:
        status.ready = False
        status.error = str(exc)
        return [], status


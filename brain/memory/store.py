from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests

from ..config import settings
from .schema import MemoryDoc, MemoryHit, MemoryStatus


class MemoryStoreError(RuntimeError):
    pass


@dataclass
class MemoryStore:
    url: str
    collection: str

    def status(self, *, expected_dim: int, allow_dim_mismatch: bool, timeout_s: float) -> MemoryStatus:
        raise NotImplementedError

    def upsert(self, docs: List[MemoryDoc], vectors: List[List[float]], timeout_s: float) -> int:
        raise NotImplementedError

    def search(
        self,
        *,
        query_vector: List[float],
        top_k: int,
        filters: Optional[Dict[str, Any]],
        since_ts_ms: Optional[int],
        timeout_s: float,
    ) -> List[MemoryHit]:
        raise NotImplementedError

    def timeline(
        self,
        *,
        kind: str,
        namespace: Optional[str],
        name: str,
        last_n: int,
        since_ts_ms: Optional[int],
        timeout_s: float,
    ) -> List[MemoryHit]:
        raise NotImplementedError


class QdrantMemoryStore(MemoryStore):
    def __init__(self, url: Optional[str] = None, collection: Optional[str] = None):
        super().__init__(url=(url or settings.qdrant_url).rstrip("/"), collection=collection or settings.qdrant_collection)
        self.session = requests.Session()

    def _request(self, method: str, path: str, *, timeout_s: float, **kwargs) -> requests.Response:
        endpoint = f"{self.url}{path}"
        resp = self.session.request(method, endpoint, timeout=timeout_s, **kwargs)
        return resp

    def _collection_info(self, timeout_s: float) -> tuple[bool, Optional[Dict[str, Any]]]:
        resp = self._request("GET", f"/collections/{self.collection}", timeout_s=timeout_s)
        if resp.status_code == 404:
            return False, None
        if resp.status_code >= 400:
            raise MemoryStoreError(f"qdrant collection check failed: {resp.status_code} {resp.text[:200]}")
        payload = resp.json()
        result = payload.get("result") or {}
        return True, result

    @staticmethod
    def _extract_collection_dim(result: Dict[str, Any]) -> Optional[int]:
        config = result.get("config") or {}
        params = config.get("params") or {}
        vectors = params.get("vectors")
        if isinstance(vectors, dict):
            size = vectors.get("size")
            if isinstance(size, int):
                return size
            default = vectors.get("default")
            if isinstance(default, dict) and isinstance(default.get("size"), int):
                return default.get("size")
        return None

    def _create_collection(self, dim: int, timeout_s: float) -> None:
        payload = {"vectors": {"size": int(dim), "distance": "Cosine"}}
        resp = self._request("PUT", f"/collections/{self.collection}", json=payload, timeout_s=timeout_s)
        if resp.status_code >= 400:
            raise MemoryStoreError(f"qdrant create collection failed: {resp.status_code} {resp.text[:200]}")

    def status(self, *, expected_dim: int, allow_dim_mismatch: bool, timeout_s: float) -> MemoryStatus:
        recs: List[str] = []
        if not settings.memory_enabled:
            return MemoryStatus(
                enabled=False,
                ready=False,
                embeddings_provider=settings.embeddings_provider,
                qdrant_url=self.url,
                collection=self.collection,
                expected_dim=expected_dim,
                error="MEMORY_ENABLED=false",
                recommendations=["Set MEMORY_ENABLED=true to enable semantic memory."],
            )
        try:
            healthy = self._request("GET", "/health", timeout_s=timeout_s)
            if healthy.status_code >= 400:
                raise MemoryStoreError(f"qdrant health failed: {healthy.status_code}")
            exists, info = self._collection_info(timeout_s)
            actual_dim = None
            if not exists:
                return MemoryStatus(
                    enabled=True,
                    ready=False,
                    embeddings_provider=settings.embeddings_provider,
                    qdrant_url=self.url,
                    collection=self.collection,
                    expected_dim=expected_dim,
                    qdrant_reachable=True,
                    collection_exists=False,
                    allow_dim_mismatch=allow_dim_mismatch,
                    error=f"collection '{self.collection}' not found",
                    recommendations=[f"Create the collection by running ingest (e.g. `make ingest`)."],
                )
            if info:
                actual_dim = self._extract_collection_dim(info)
            ready = True
            error = None
            if actual_dim is not None and actual_dim != expected_dim and not allow_dim_mismatch:
                ready = False
                error = f"collection dim mismatch expected={expected_dim} actual={actual_dim}"
                recs.append(
                    "Set ALLOW_DIM_MISMATCH=true only for temporary testing, or recreate the collection with matching vector size."
                )
            return MemoryStatus(
                enabled=True,
                ready=ready,
                embeddings_provider=settings.embeddings_provider,
                qdrant_url=self.url,
                collection=self.collection,
                expected_dim=expected_dim,
                actual_dim=actual_dim,
                qdrant_reachable=True,
                collection_exists=bool(exists),
                allow_dim_mismatch=allow_dim_mismatch,
                error=error,
                recommendations=recs,
            )
        except Exception as exc:
            recs.append("Ensure Qdrant is reachable and QDRANT_URL points to the correct endpoint.")
            return MemoryStatus(
                enabled=True,
                ready=False,
                embeddings_provider=settings.embeddings_provider,
                qdrant_url=self.url,
                collection=self.collection,
                expected_dim=expected_dim,
                qdrant_reachable=False,
                collection_exists=False,
                allow_dim_mismatch=allow_dim_mismatch,
                error=str(exc),
                recommendations=recs,
            )

    def upsert(self, docs: List[MemoryDoc], vectors: List[List[float]], timeout_s: float) -> int:
        if len(docs) != len(vectors):
            raise MemoryStoreError("docs/vectors length mismatch")
        exists, _ = self._collection_info(timeout_s)
        if not exists and vectors:
            dim = len(vectors[0])
            self._create_collection(dim, timeout_s)
        points = []
        for doc, vec in zip(docs, vectors):
            points.append(
                {
                    "id": doc.doc_id or str(uuid.uuid4()),
                    "vector": vec,
                    "payload": doc.model_dump(),
                }
            )
        if not points:
            return 0
        resp = self._request(
            "PUT",
            f"/collections/{self.collection}/points",
            timeout_s=timeout_s,
            json={"points": points},
        )
        if resp.status_code >= 400:
            raise MemoryStoreError(f"qdrant upsert failed: {resp.status_code} {resp.text[:200]}")
        return len(points)

    @staticmethod
    def _build_filter(filters: Optional[Dict[str, Any]], since_ts_ms: Optional[int]) -> Optional[Dict[str, Any]]:
        must: List[Dict[str, Any]] = []
        data = filters or {}
        if data.get("kind_ref"):
            must.append({"key": "kind", "match": {"value": str(data.get("kind_ref"))}})
        if data.get("namespace"):
            must.append({"key": "namespace", "match": {"value": str(data.get("namespace"))}})
        if data.get("name"):
            must.append({"key": "name", "match": {"value": str(data.get("name"))}})
        tags = data.get("tags")
        if isinstance(tags, list) and tags:
            must.append({"key": "tags", "match": {"any": [str(t) for t in tags[:10]]}})
        if since_ts_ms is not None:
            must.append({"key": "ts", "range": {"gte": int(since_ts_ms)}})
        if not must:
            return None
        return {"must": must}

    @staticmethod
    def _to_hit(row: Dict[str, Any]) -> MemoryHit:
        payload = row.get("payload") or {}
        return MemoryHit(
            doc_id=str(row.get("id") or payload.get("doc_id") or ""),
            score=float(row.get("score") or 0.0),
            ts=int(payload.get("ts") or int(time.time() * 1000)),
            kind=payload.get("kind"),
            namespace=payload.get("namespace"),
            name=payload.get("name"),
            doc_type=payload.get("doc_type"),
            text=str(payload.get("text") or ""),
            tags=list(payload.get("tags") or []),
            source=payload.get("source"),
            payload=payload,
        )

    def search(
        self,
        *,
        query_vector: List[float],
        top_k: int,
        filters: Optional[Dict[str, Any]],
        since_ts_ms: Optional[int],
        timeout_s: float,
    ) -> List[MemoryHit]:
        body: Dict[str, Any] = {
            "vector": query_vector,
            "limit": max(1, int(top_k)),
            "with_payload": True,
        }
        q_filter = self._build_filter(filters, since_ts_ms)
        if q_filter:
            body["filter"] = q_filter
        resp = self._request(
            "POST",
            f"/collections/{self.collection}/points/search",
            timeout_s=timeout_s,
            json=body,
        )
        if resp.status_code >= 400:
            raise MemoryStoreError(f"qdrant search failed: {resp.status_code} {resp.text[:200]}")
        payload = resp.json()
        rows = payload.get("result") or []
        return [self._to_hit(r) for r in rows if isinstance(r, dict)]

    def timeline(
        self,
        *,
        kind: str,
        namespace: Optional[str],
        name: str,
        last_n: int,
        since_ts_ms: Optional[int],
        timeout_s: float,
    ) -> List[MemoryHit]:
        q_filter = self._build_filter(
            {"kind_ref": kind, "namespace": namespace, "name": name},
            since_ts_ms,
        )
        body = {
            "limit": max(int(last_n) * 5, 20),
            "with_payload": True,
        }
        if q_filter:
            body["filter"] = q_filter
        resp = self._request(
            "POST",
            f"/collections/{self.collection}/points/scroll",
            timeout_s=timeout_s,
            json=body,
        )
        if resp.status_code >= 400:
            raise MemoryStoreError(f"qdrant timeline failed: {resp.status_code} {resp.text[:200]}")
        payload = resp.json()
        rows = payload.get("result", {}).get("points") or []
        hits = [self._to_hit(r) for r in rows if isinstance(r, dict)]
        hits.sort(key=lambda h: h.ts, reverse=True)
        return hits[: max(1, int(last_n))]


__all__ = ["MemoryStore", "QdrantMemoryStore", "MemoryStoreError"]

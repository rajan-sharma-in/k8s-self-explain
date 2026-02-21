from __future__ import annotations

from typing import Iterable, List
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models

from .embedding import VECTOR_SIZE


def get_client(url: str) -> QdrantClient:
    return QdrantClient(url=url)


def ensure_collection(client: QdrantClient, name: str):
    # qdrant-client 1.7.x doesn't expose `collection_exists`; check via list instead.
    collections = client.get_collections().collections or []
    if any(c.name == name for c in collections):
        return
    client.create_collection(
        collection_name=name,
        vectors_config=models.VectorParams(size=VECTOR_SIZE, distance=models.Distance.COSINE),
    )


def upsert_documents(client: QdrantClient, collection: str, docs: Iterable[dict]):
    points: List[models.PointStruct] = []
    for doc in docs:
        # Qdrant 1.7 accepts numeric or UUID ids; derive deterministic UUID from doc_id.
        point_id = str(uuid5(NAMESPACE_URL, doc["doc_id"]))
        points.append(
            models.PointStruct(
                id=point_id,
                vector=doc["vector"],
                payload={k: v for k, v in doc.items() if k not in {"doc_id", "vector"}},
            )
        )
    if not points:
        return
    client.upsert(collection_name=collection, points=points)


def search(client: QdrantClient, collection: str, vector: list, limit: int = 6):
    return client.search(collection_name=collection, query_vector=vector, limit=limit, with_payload=True)


def search_with_filter(client: QdrantClient, collection: str, vector: list, limit: int, field: str, value: str):
    flt = models.Filter(
        must=[models.FieldCondition(key=field, match=models.MatchValue(value=value))]
    )
    return client.search(collection_name=collection, query_vector=vector, limit=limit, with_payload=True, query_filter=flt)

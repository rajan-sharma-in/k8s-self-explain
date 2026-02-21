from __future__ import annotations

import hashlib
import math
from typing import List, Optional
try:  # pragma: no cover - fallback for test environments without requests installed
    import requests
except ImportError:  # pragma: no cover
    requests = None

from ..config import settings


VECTOR_SIZE = 384


def hash_embed(text: str, dim: int = VECTOR_SIZE) -> List[float]:
    """Deterministic hashing embed (no external models)."""
    vec = [0.0] * dim
    for token in text.lower().split():
        if not token:
            continue
        h = int(hashlib.sha256(token.encode("utf-8")).hexdigest(), 16)
        idx = h % dim
        sign = 1.0 if (h & 1) else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


def http_embed(text: str) -> Optional[List[float]]:
    """
    Call external embedding endpoint if configured.
    Supports OpenAI-style /v1/embeddings response.
    """
    if not settings.embedding_endpoint or requests is None:
        return None
    try:
        resp = requests.post(
            f"{settings.embedding_endpoint}/v1/embeddings",
            json={"model": settings.embedding_model, "input": text},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        if not data:
            return None
        return data[0].get("embedding")
    except Exception:
        return None


def get_embedding(text: str) -> List[float]:
    emb = http_embed(text)
    if emb:
        return emb
    return hash_embed(text)

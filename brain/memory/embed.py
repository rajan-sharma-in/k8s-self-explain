from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import requests

from ..config import settings


class EmbeddingError(RuntimeError):
    pass


@dataclass
class EmbeddingsProvider:
    name: str
    configured: bool
    endpoint: Optional[str]
    model: str
    dimension: int

    def embed(self, texts: List[str], timeout_s: float) -> List[List[float]]:
        raise NotImplementedError


class NoneEmbeddingsProvider(EmbeddingsProvider):
    def __init__(self):
        super().__init__(name="none", configured=False, endpoint=None, model="", dimension=0)

    def embed(self, texts: List[str], timeout_s: float) -> List[List[float]]:
        del texts, timeout_s
        raise EmbeddingError("embeddings provider not configured")


class OpenAIEmbeddingsProvider(EmbeddingsProvider):
    def __init__(self, endpoint: Optional[str], model: str, api_key: Optional[str]):
        base = (endpoint or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key
        super().__init__(
            name="openai",
            configured=bool(api_key),
            endpoint=base,
            model=model or "text-embedding-3-small",
            dimension=1536,
        )

    def embed(self, texts: List[str], timeout_s: float) -> List[List[float]]:
        if not self.configured:
            raise EmbeddingError("OPENAI_API_KEY is missing for embeddings")
        resp = requests.post(
            f"{self.endpoint}/embeddings",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={"model": self.model, "input": texts},
            timeout=timeout_s,
        )
        if resp.status_code >= 400:
            raise EmbeddingError(f"openai embeddings http {resp.status_code}: {resp.text[:240]}")
        payload = resp.json()
        data = payload.get("data") or []
        vectors = [row.get("embedding") for row in data if isinstance(row, dict)]
        if len(vectors) != len(texts):
            raise EmbeddingError("embeddings response size mismatch")
        return vectors


class LocalHttpEmbeddingsProvider(EmbeddingsProvider):
    def __init__(self, endpoint: Optional[str], model: str, dimension: int):
        base = (endpoint or "").rstrip("/")
        if base and not base.endswith("/v1/embeddings"):
            if base.endswith("/v1"):
                base = base + "/embeddings"
            else:
                base = base + "/v1/embeddings"
        super().__init__(
            name="local_http",
            configured=bool(base),
            endpoint=base or None,
            model=model,
            dimension=max(1, int(dimension)),
        )

    def embed(self, texts: List[str], timeout_s: float) -> List[List[float]]:
        if not self.configured or not self.endpoint:
            raise EmbeddingError("EMBEDDING_ENDPOINT is missing for local_http provider")
        resp = requests.post(
            self.endpoint,
            json={"model": self.model, "input": texts},
            timeout=timeout_s,
        )
        if resp.status_code >= 400:
            raise EmbeddingError(f"local embeddings http {resp.status_code}: {resp.text[:240]}")
        payload = resp.json()
        data = payload.get("data") or payload.get("embeddings") or []
        vectors: List[List[float]] = []
        if isinstance(data, list) and data and isinstance(data[0], dict):
            vectors = [row.get("embedding") for row in data if isinstance(row, dict)]
        elif isinstance(data, list):
            vectors = data  # already nested vector list
        if len(vectors) != len(texts):
            raise EmbeddingError("local embeddings response size mismatch")
        return vectors


def build_embeddings_provider() -> EmbeddingsProvider:
    provider = str(settings.embeddings_provider or "none").strip().lower()
    if provider == "openai":
        return OpenAIEmbeddingsProvider(
            endpoint=settings.openai_embeddings_endpoint,
            model=settings.openai_embeddings_model,
            api_key=settings.openai_api_key,
        )
    if provider == "local_http":
        return LocalHttpEmbeddingsProvider(
            endpoint=settings.embedding_endpoint,
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
        )
    return NoneEmbeddingsProvider()


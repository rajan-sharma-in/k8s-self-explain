from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional
from pathlib import Path
import uuid
import time


@dataclass
class Settings:
    namespace_raw: str = os.getenv("NAMESPACE", "demo-aiops")
    qdrant_url: str = os.getenv("QDRANT_URL", "http://localhost:6333")
    qdrant_collection: str = os.getenv("QDRANT_COLLECTION", "docs")
    state_file: Path = Path(os.getenv("BRAIN_STATE_FILE", ".brain_state.json")).expanduser()
    ingest_interval: int = int(os.getenv("INGEST_INTERVAL", "10"))
    brain_port: int = int(os.getenv("BRAIN_PORT", "7007"))
    top_k: int = int(os.getenv("TOP_K", "6"))
    embedding_endpoint: str | None = os.getenv("EMBEDDING_ENDPOINT", "http://embed:8080")
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "intfloat/e5-small-v2")
    embedding_dimension: int = int(os.getenv("EMBEDDING_DIMENSION", "384"))
    embeddings_provider: str = os.getenv("EMBEDDINGS_PROVIDER", "none").strip().lower()
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
    openai_embeddings_model: str = os.getenv("OPENAI_EMBEDDINGS_MODEL", "text-embedding-3-small")
    openai_embeddings_endpoint: str | None = os.getenv("OPENAI_EMBEDDINGS_ENDPOINT", "https://api.openai.com/v1")
    memory_enabled: bool = os.getenv("MEMORY_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    memory_write_enabled: bool = os.getenv("MEMORY_WRITE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    memory_top_k: int = int(os.getenv("MEMORY_TOP_K", "6"))
    memory_timewindow_default_days: int = int(os.getenv("MEMORY_TIMEWINDOW_DEFAULT_DAYS", "7"))
    memory_timeout_s: float = float(os.getenv("MEMORY_TIMEOUT_S", "2.0"))
    allow_dim_mismatch: bool = os.getenv("ALLOW_DIM_MISMATCH", "false").strip().lower() in {"1", "true", "yes", "on"}
    max_memory_docs_per_run: int = int(os.getenv("MAX_MEMORY_DOCS_PER_RUN", "40"))
    llm_endpoint: str | None = os.getenv("LLM_ENDPOINT", "http://llm:11434")
    llm_model: str = os.getenv("LLM_MODEL", "tinyllama")

    # Canonical selector config.
    llm_selector_provider: str = os.getenv("LLM_SELECTOR_PROVIDER", "").strip().lower() or (
        "ollama" if (os.getenv("LLM_SELECTOR_ENDPOINT") or os.getenv("TEMPLATE_LLM_ENDPOINT")) else "none"
    )
    llm_selector_endpoint: str | None = os.getenv("LLM_SELECTOR_ENDPOINT") or os.getenv("TEMPLATE_LLM_ENDPOINT")
    llm_selector_model: str = os.getenv("LLM_SELECTOR_MODEL") or os.getenv("LLM_MODEL", "tinyllama")
    llm_selector_api_key: str | None = os.getenv("LLM_SELECTOR_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("AZURE_OPENAI_API_KEY")
    llm_selector_api_version: str | None = os.getenv("LLM_SELECTOR_API_VERSION") or os.getenv("AZURE_OPENAI_API_VERSION")
    llm_selector_region: str | None = os.getenv("LLM_SELECTOR_REGION") or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    llm_selector_timeout_seconds: float = float(
        os.getenv("LLM_SELECTOR_TIMEOUT_S")
        or os.getenv("TEMPLATE_LLM_TIMEOUT_SECONDS")
        or "1.5"
    )
    llm_selector_circuit_failures: int = int(
        os.getenv("LLM_SELECTOR_CIRCUIT_FAILURES")
        or "3"
    )
    llm_selector_circuit_cooldown_seconds: float = float(
        os.getenv("LLM_SELECTOR_CIRCUIT_COOLDOWN_S")
        or "60"
    )
    llm_selector_health_timeout_seconds: float = float(
        os.getenv("LLM_SELECTOR_HEALTH_TIMEOUT_S")
        or "0"
    )

    # Canonical rewrite config (optional).
    llm_rewrite_provider: str = os.getenv("LLM_REWRITE_PROVIDER", "").strip().lower() or (
        "ollama" if (os.getenv("LLM_REWRITE_ENDPOINT") or os.getenv("EXPLAINER_LLM_ENDPOINT")) else "none"
    )
    llm_rewrite_endpoint: str | None = os.getenv("LLM_REWRITE_ENDPOINT") or os.getenv("EXPLAINER_LLM_ENDPOINT")
    llm_rewrite_model: str = os.getenv("LLM_REWRITE_MODEL") or os.getenv("LLM_MODEL", "tinyllama")
    llm_rewrite_api_key: str | None = os.getenv("LLM_REWRITE_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("AZURE_OPENAI_API_KEY")
    llm_rewrite_api_version: str | None = os.getenv("LLM_REWRITE_API_VERSION") or os.getenv("AZURE_OPENAI_API_VERSION")
    llm_rewrite_region: str | None = os.getenv("LLM_REWRITE_REGION") or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    llm_rewrite_timeout_seconds: float = float(
        os.getenv("LLM_REWRITE_TIMEOUT_S")
        or os.getenv("EXPLAINER_LLM_TIMEOUT_SECONDS")
        or "1.0"
    )
    llm_rewrite_health_timeout_seconds: float = float(
        os.getenv("LLM_REWRITE_HEALTH_TIMEOUT_S")
        or "0"
    )
    llm_budget_ms: int = int(os.getenv("LLM_BUDGET_MS", "1500"))
    llm_inventory_budget_ms: int = int(os.getenv("LLM_INVENTORY_BUDGET_MS", "1500"))
    run_id: str = os.getenv("BRAIN_RUN_ID", str(uuid.uuid4()))
    stale_vector_seconds: int = int(os.getenv("STALE_VECTOR_SECONDS", "1800"))  # 30m default

    def __post_init__(self):
        self.namespace: Optional[str]
        if self.namespace_raw.lower() in {"", "*", "all"}:
            self.namespace = None  # None signifies all namespaces
        else:
            self.namespace = self.namespace_raw
        self.start_time = time.time()

        # Health probes should be slightly more forgiving than main selector call.
        if self.llm_selector_health_timeout_seconds <= 0:
            self.llm_selector_health_timeout_seconds = max(self.llm_selector_timeout_seconds + 0.4, 0.8)
        if self.llm_rewrite_health_timeout_seconds <= 0:
            self.llm_rewrite_health_timeout_seconds = max(self.llm_rewrite_timeout_seconds + 1.0, 2.0)
        self.llm_selector_circuit_failures = max(1, int(self.llm_selector_circuit_failures))
        self.llm_selector_circuit_cooldown_seconds = max(1.0, float(self.llm_selector_circuit_cooldown_seconds))
        self.llm_inventory_budget_ms = max(0, int(self.llm_inventory_budget_ms))
        self.memory_top_k = max(1, int(self.memory_top_k))
        self.memory_timeout_s = max(0.2, float(self.memory_timeout_s))
        self.max_memory_docs_per_run = max(1, int(self.max_memory_docs_per_run))

    @property
    def scope_all(self) -> bool:
        return self.namespace is None

    # Legacy aliases kept for backward compatibility.
    @property
    def template_llm_endpoint(self) -> str | None:
        return self.llm_selector_endpoint

    @template_llm_endpoint.setter
    def template_llm_endpoint(self, value: str | None) -> None:
        self.llm_selector_endpoint = value
        if self.llm_selector_provider == "none" and value:
            self.llm_selector_provider = "ollama"

    @property
    def explainer_llm_endpoint(self) -> str | None:
        return self.llm_rewrite_endpoint

    @explainer_llm_endpoint.setter
    def explainer_llm_endpoint(self, value: str | None) -> None:
        self.llm_rewrite_endpoint = value
        if self.llm_rewrite_provider == "none" and value:
            self.llm_rewrite_provider = "ollama"

    @property
    def template_llm_timeout_seconds(self) -> float:
        return self.llm_selector_timeout_seconds

    @template_llm_timeout_seconds.setter
    def template_llm_timeout_seconds(self, value: float) -> None:
        self.llm_selector_timeout_seconds = float(value)

    @property
    def explainer_llm_timeout_seconds(self) -> float:
        return self.llm_rewrite_timeout_seconds

    @explainer_llm_timeout_seconds.setter
    def explainer_llm_timeout_seconds(self, value: float) -> None:
        self.llm_rewrite_timeout_seconds = float(value)


settings = Settings()

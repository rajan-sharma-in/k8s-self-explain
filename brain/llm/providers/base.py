from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict


class LLMProvider(ABC):
    name: str = "unknown"

    def __init__(self, *, endpoint: str | None, model: str | None, api_key: str | None = None, api_version: str | None = None, extra: Dict[str, Any] | None = None):
        self.endpoint = (endpoint or "").rstrip("/")
        self.model = model or ""
        self.api_key = api_key
        self.api_version = api_version
        self.extra = extra or {}

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.model)

    @property
    def cache_key(self) -> str:
        return f"{self.name}|{self.endpoint}|{self.model}|{self.api_version or ''}"

    @abstractmethod
    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        raise NotImplementedError

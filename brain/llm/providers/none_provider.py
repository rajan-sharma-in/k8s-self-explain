from __future__ import annotations

from typing import Any, Dict

from .base import LLMProvider


class NoneProvider(LLMProvider):
    name = "none"

    @property
    def configured(self) -> bool:
        return False

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        del schema, prompt, timeout_s
        raise RuntimeError("LLM provider is disabled")

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        del prompt, timeout_s
        raise RuntimeError("LLM provider is disabled")

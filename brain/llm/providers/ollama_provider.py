from __future__ import annotations

from typing import Any, Dict

import requests

from .base import LLMProvider
from .utils import extract_json


class OllamaProvider(LLMProvider):
    name = "ollama"

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        del schema
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "Return JSON only."},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "format": "json",
        }
        resp = requests.post(f"{self.endpoint}/api/chat", json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"template llm http {resp.status_code}: {resp.text[:240]}")
        raw = ((resp.json() or {}).get("message") or {}).get("content", "")
        return extract_json(raw)

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "Rewrite for clarity only. Do not add facts."},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
        resp = requests.post(f"{self.endpoint}/api/chat", json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"rewrite llm http {resp.status_code}: {resp.text[:240]}")
        return str(((resp.json() or {}).get("message") or {}).get("content", "")).strip()

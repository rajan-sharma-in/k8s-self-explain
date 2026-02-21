from __future__ import annotations

from typing import Any, Dict

import requests

from .base import LLMProvider
from .utils import extract_json
from .openai_provider import _extract_openai_text


class AzureOpenAIProvider(LLMProvider):
    name = "azure"

    def _headers(self) -> Dict[str, str]:
        if not self.api_key:
            raise RuntimeError("AZURE_OPENAI_API_KEY is not configured")
        return {"api-key": self.api_key, "Content-Type": "application/json"}

    def _url(self) -> str:
        if not self.endpoint:
            raise RuntimeError("LLM selector/rewrite endpoint is not configured")
        version = self.api_version or "2024-08-01-preview"
        deployment = self.model
        return f"{self.endpoint}/openai/deployments/{deployment}/chat/completions?api-version={version}"

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        payload = {
            "messages": [
                {"role": "system", "content": "Return strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "selection",
                    "schema": schema,
                    "strict": True,
                },
            },
        }
        resp = requests.post(self._url(), headers=self._headers(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"template llm http {resp.status_code}: {resp.text[:240]}")
        text = _extract_openai_text(resp.json() or {})
        return extract_json(text)

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        payload = {
            "messages": [
                {"role": "system", "content": "Rewrite for readability only. No new facts."},
                {"role": "user", "content": prompt},
            ],
        }
        resp = requests.post(self._url(), headers=self._headers(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"rewrite llm http {resp.status_code}: {resp.text[:240]}")
        return _extract_openai_text(resp.json() or {}).strip()

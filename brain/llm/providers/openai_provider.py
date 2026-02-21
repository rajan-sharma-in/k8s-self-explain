from __future__ import annotations

import json
from typing import Any, Dict

import requests

from .base import LLMProvider
from .utils import extract_json


def _extract_openai_text(payload: Dict[str, Any]) -> str:
    # Responses API payload
    output = payload.get("output") or []
    for item in output:
        for chunk in item.get("content") or []:
            text = chunk.get("text")
            if text:
                return str(text)
    # Chat Completions payload
    choices = payload.get("choices") or []
    if choices:
        msg = (choices[0] or {}).get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    return str(c.get("text") or "")
    return ""


class OpenAIProvider(LLMProvider):
    name = "openai"

    def _headers(self) -> Dict[str, str]:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        payload = {
            "model": self.model,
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
        url = f"{self.endpoint or 'https://api.openai.com/v1'}/chat/completions"
        resp = requests.post(url, headers=self._headers(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"template llm http {resp.status_code}: {resp.text[:240]}")
        text = _extract_openai_text(resp.json() or {})
        return extract_json(text)

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "Rewrite for readability only. No new facts."},
                {"role": "user", "content": prompt},
            ],
        }
        url = f"{self.endpoint or 'https://api.openai.com/v1'}/chat/completions"
        resp = requests.post(url, headers=self._headers(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"rewrite llm http {resp.status_code}: {resp.text[:240]}")
        return _extract_openai_text(resp.json() or {}).strip()

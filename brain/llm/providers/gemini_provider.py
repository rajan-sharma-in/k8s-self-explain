from __future__ import annotations

import json
from typing import Any, Dict

import requests

from .base import LLMProvider
from .utils import extract_json


class GeminiProvider(LLMProvider):
    name = "gemini"

    _TYPE_MAP = {
        "string": "STRING",
        "number": "NUMBER",
        "integer": "INTEGER",
        "boolean": "BOOLEAN",
        "array": "ARRAY",
        "object": "OBJECT",
    }

    def _url(self) -> str:
        base = self.endpoint or "https://generativelanguage.googleapis.com/v1beta"
        api_key = self.api_key or self.extra.get("api_key")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        return f"{base}/models/{self.model}:generateContent?key={api_key}"

    def _extract_text(self, payload: Dict[str, Any]) -> str:
        candidates = payload.get("candidates") or []
        if not candidates:
            return ""
        parts = (((candidates[0] or {}).get("content") or {}).get("parts") or [])
        if not parts:
            return ""
        return str((parts[0] or {}).get("text") or "")

    def _to_gemini_schema(self, schema: Dict[str, Any]) -> Dict[str, Any]:
        """
        Convert JSON schema-like dict into Gemini response_schema subset.
        Gemini rejects fields like additionalProperties.
        """

        def _convert(node: Any) -> Any:
            if not isinstance(node, dict):
                return node

            out: Dict[str, Any] = {}
            raw_type = node.get("type")
            nullable = False
            if isinstance(raw_type, list):
                non_null = [t for t in raw_type if t != "null"]
                nullable = "null" in raw_type
                raw_type = non_null[0] if non_null else None
            if isinstance(raw_type, str):
                out["type"] = self._TYPE_MAP.get(raw_type.lower(), raw_type.upper())
            if nullable:
                out["nullable"] = True

            if "enum" in node and isinstance(node["enum"], list):
                out["enum"] = [v for v in node["enum"] if v is not None]

            if "required" in node and isinstance(node["required"], list):
                out["required"] = [str(v) for v in node["required"]]

            if "properties" in node and isinstance(node["properties"], dict):
                props: Dict[str, Any] = {}
                for k, v in node["properties"].items():
                    props[str(k)] = _convert(v)
                out["properties"] = props

            if "items" in node and isinstance(node["items"], dict):
                out["items"] = _convert(node["items"])

            # Keep only Gemini-compatible keys.
            allowed = {"type", "nullable", "enum", "required", "properties", "items", "description"}
            return {k: v for k, v in out.items() if k in allowed}

        converted = _convert(schema)
        if not isinstance(converted, dict) or "type" not in converted:
            return {"type": "OBJECT"}
        return converted

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "response_mime_type": "application/json",
                "response_schema": self._to_gemini_schema(schema),
                "temperature": 0.0,
            },
        }
        resp = requests.post(self._url(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            # Fallback: keep JSON-only mime type but omit response_schema for compatibility.
            retry_payload = {
                "contents": payload["contents"],
                "generationConfig": {
                    "response_mime_type": "application/json",
                    "temperature": 0.0,
                },
            }
            retry = requests.post(self._url(), json=retry_payload, timeout=max(timeout_s, 0.1))
            if retry.status_code >= 400:
                raise RuntimeError(f"template llm http {retry.status_code}: {retry.text[:240]}")
            return extract_json(self._extract_text(retry.json() or {}))
        return extract_json(self._extract_text(resp.json() or {}))

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.0},
        }
        resp = requests.post(self._url(), json=payload, timeout=max(timeout_s, 0.1))
        if resp.status_code >= 400:
            raise RuntimeError(f"rewrite llm http {resp.status_code}: {resp.text[:240]}")
        return self._extract_text(resp.json() or {}).strip()

from __future__ import annotations

import json
from typing import Any, Dict

from .base import LLMProvider
from .utils import extract_json


class BedrockProvider(LLMProvider):
    name = "bedrock"

    def _client(self):
        try:
            import boto3
        except Exception as exc:  # pragma: no cover
            raise RuntimeError("boto3 is required for bedrock provider") from exc
        region = self.extra.get("region") or self.extra.get("aws_region")
        if not region:
            import os

            region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        return boto3.client("bedrock-runtime", region_name=region)

    @staticmethod
    def _extract_text(payload: Dict[str, Any]) -> str:
        output = payload.get("output") or {}
        message = output.get("message") or {}
        for part in message.get("content") or []:
            text = part.get("text")
            if text:
                return str(text)
        # fallback for invoke_model responses
        body = payload.get("body")
        if isinstance(body, (bytes, bytearray)):
            try:
                parsed = json.loads(body.decode("utf-8"))
                completion = parsed.get("completion") or ""
                if completion:
                    return str(completion)
            except Exception:
                return ""
        return ""

    def generate_json(self, *, schema: Dict[str, Any], prompt: str, timeout_s: float) -> Dict[str, Any]:
        del timeout_s
        client = self._client()
        composed = (
            "Return strict JSON matching this schema: "
            + json.dumps(schema)
            + "\nQuestion payload:\n"
            + prompt
        )
        resp = client.converse(
            modelId=self.model,
            messages=[{"role": "user", "content": [{"text": composed}]}],
            inferenceConfig={"temperature": 0.0, "maxTokens": 512},
        )
        text = self._extract_text(resp or {})
        return extract_json(text)

    def generate_text(self, *, prompt: str, timeout_s: float) -> str:
        del timeout_s
        client = self._client()
        resp = client.converse(
            modelId=self.model,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"temperature": 0.0, "maxTokens": 256},
        )
        return self._extract_text(resp or {}).strip()

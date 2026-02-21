from __future__ import annotations

import json
import re
from typing import Any, Dict


def clean_json_blob(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
    return cleaned


def extract_json(text: str) -> Dict[str, Any]:
    payload = clean_json_blob(text)
    if not payload:
        return {}
    return json.loads(payload)

from __future__ import annotations

import copy
import json
import re
from typing import Any, Dict


_REDACT_KEY_RE = re.compile(r"(secret|token|password|passwd|apikey|api_key|authorization|bearer)", re.IGNORECASE)
_BASE64ISH_RE = re.compile(r"\b[A-Za-z0-9+/]{64,}={0,2}\b")


def _is_sensitive_key(key: str) -> bool:
    return bool(_REDACT_KEY_RE.search(str(key or "")))


def safe_metadata_map(raw: Dict[str, Any]) -> Dict[str, str]:
    safe: Dict[str, str] = {}
    for k, v in (raw or {}).items():
        if _is_sensitive_key(str(k)):
            continue
        text = str(v)
        if len(text) > 200:
            text = text[:200] + "..."
        safe[str(k)] = text
    return safe


def redact_text(text: str, max_len: int = 1800) -> str:
    out = str(text or "")
    out = _BASE64ISH_RE.sub("<redacted_blob>", out)
    out = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+", r"\1<redacted>", out)
    if len(out) > max_len:
        out = out[:max_len] + "..."
    return out


def redact_k8s_object(obj: Dict[str, Any], *, kind: str) -> Dict[str, Any]:
    payload = copy.deepcopy(obj or {})
    meta = payload.setdefault("metadata", {})
    meta["labels"] = safe_metadata_map(meta.get("labels") or {})
    meta["annotations"] = safe_metadata_map(meta.get("annotations") or {})

    if str(kind).lower() == "secret":
        payload.pop("data", None)
        payload.pop("stringData", None)
        spec = payload.get("spec")
        if isinstance(spec, dict):
            spec.pop("data", None)
            spec.pop("stringData", None)

    return payload


def object_text(obj: Dict[str, Any], *, kind: str) -> str:
    safe_obj = redact_k8s_object(obj, kind=kind)
    if str(kind).lower() == "secret":
        meta = safe_obj.get("metadata") or {}
        secret_type = safe_obj.get("type")
        return json.dumps(
            {
                "kind": safe_obj.get("kind") or kind,
                "name": meta.get("name"),
                "namespace": meta.get("namespace"),
                "type": secret_type,
                "labels": meta.get("labels") or {},
                "annotations": meta.get("annotations") or {},
            },
            sort_keys=True,
            default=str,
        )
    return redact_text(json.dumps(safe_obj, sort_keys=True, default=str))


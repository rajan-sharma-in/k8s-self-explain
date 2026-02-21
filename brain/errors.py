from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from kubernetes.client import ApiException


def _extract_message(exc: ApiException) -> str:
    body = getattr(exc, "body", None)
    if not body:
        return str(getattr(exc, "reason", None) or str(exc))
    try:
        payload = json.loads(body)
        if isinstance(payload, dict):
            return str(payload.get("message") or payload.get("error") or payload)
    except Exception:
        pass
    return str(body)[:400]


def format_api_exception(
    exc: ApiException,
    *,
    kind: Optional[str] = None,
    name: Optional[str] = None,
    namespace: Optional[str] = None,
    debug: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Normalize Kubernetes API errors into concise fields.
    """
    if debug is None:
        debug = os.getenv("BRAIN_DEBUG", "0") == "1"

    message = _extract_message(exc)
    out: Dict[str, Any] = {
        "status": getattr(exc, "status", None),
        "reason": getattr(exc, "reason", None),
        "message": message,
    }
    if kind:
        out["kind"] = kind
    if name:
        out["name"] = name
    if namespace not in (None, ""):
        out["namespace"] = namespace

    if debug:
        out["headers"] = getattr(exc, "headers", None)
        out["body"] = getattr(exc, "body", None)
    return out


def format_api_exception_text(
    exc: ApiException,
    *,
    kind: Optional[str] = None,
    name: Optional[str] = None,
    namespace: Optional[str] = None,
    debug: Optional[bool] = None,
) -> str:
    payload = format_api_exception(exc, kind=kind, name=name, namespace=namespace, debug=debug)
    parts = [
        f"status={payload.get('status')}",
        f"reason={payload.get('reason')}",
        f"message={payload.get('message')}",
    ]
    if payload.get("kind"):
        parts.append(f"kind={payload.get('kind')}")
    if payload.get("name"):
        parts.append(f"name={payload.get('name')}")
    if payload.get("namespace"):
        parts.append(f"namespace={payload.get('namespace')}")
    if payload.get("body") is not None and (debug or False):
        parts.append(f"body={payload.get('body')}")
    return "; ".join(str(p) for p in parts)

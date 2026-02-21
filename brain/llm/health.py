from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

from .providers import LLMProvider


_HEALTH_CACHE: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()


def check_llm_health(
    provider: LLMProvider,
    *,
    timeout_s: float,
    budget_ms: int,
    cache_ttl_s: float = 30.0,
) -> Dict[str, Any]:
    now = time.time()
    if not provider.configured:
        return {"ok": False, "latency_ms": 0, "error": "provider not configured", "cached": False}

    key = provider.cache_key
    with _LOCK:
        cached = _HEALTH_CACHE.get(key)
        if cached and (now - float(cached.get("ts", 0.0))) < cache_ttl_s:
            return {
                "ok": bool(cached.get("ok")),
                "latency_ms": int(cached.get("latency_ms", 0)),
                "error": cached.get("error"),
                "cached": True,
            }

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["status"],
        "properties": {
            "status": {"type": "string", "enum": ["ok"]},
        },
    }
    started = time.perf_counter()
    ok = False
    error: Optional[str] = None
    try:
        payload = provider.generate_json(
            schema=schema,
            prompt='Return JSON only: {"status":"ok"}',
            timeout_s=max(timeout_s, 0.1),
        )
        ok = payload.get("status") == "ok"
        if not ok:
            error = "invalid health payload"
    except Exception as exc:
        error = str(exc)
    latency_ms = int((time.perf_counter() - started) * 1000)
    budget = int(max(budget_ms, 1))
    slow = latency_ms > budget
    hard_fail = latency_ms > int(budget * 1.5)
    if hard_fail:
        ok = False
        error = error or f"latency {latency_ms}ms exceeds hard threshold {int(budget * 1.5)}ms (budget {budget}ms)"

    row = {"ok": ok, "latency_ms": latency_ms, "error": error, "slow": slow, "budget_ms": budget, "ts": now}
    with _LOCK:
        _HEALTH_CACHE[key] = row
    return {
        "ok": ok,
        "latency_ms": latency_ms,
        "error": error,
        "slow": slow,
        "budget_ms": budget,
        "cached": False,
    }

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional


class TraceRecorder:
    """
    Lightweight sync tracer for request-stage timings.
    """

    def __init__(self, request_id: Optional[str] = None):
        self.request_id = request_id or str(uuid.uuid4())
        self.started_at = time.perf_counter()
        self.durations_ms: Dict[str, float] = {}
        self.annotations: Dict[str, Any] = {}
        self._starts: Dict[str, list[float]] = {}

    def start_timer(self, name: str) -> None:
        self._starts.setdefault(name, []).append(time.perf_counter())

    def stop_timer(self, name: str) -> float:
        stack = self._starts.get(name) or []
        if not stack:
            return 0.0
        started = stack.pop()
        delta = (time.perf_counter() - started) * 1000.0
        self.durations_ms[name] = self.durations_ms.get(name, 0.0) + delta
        return delta

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        self.start_timer(name)
        try:
            yield
        finally:
            self.stop_timer(name)

    def annotate(self, key: str, value: Any) -> None:
        self.annotations[key] = value

    @property
    def total_ms(self) -> float:
        return (time.perf_counter() - self.started_at) * 1000.0

    def slowest(self, top_n: int = 3) -> list[tuple[str, float]]:
        ordered = sorted(self.durations_ms.items(), key=lambda kv: kv[1], reverse=True)
        return ordered[:top_n]

    def to_dict(self, *, include_annotations: bool = True) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "request_id": self.request_id,
            "total_ms": round(self.total_ms, 2),
            "timing_ms": {k: round(v, 2) for k, v in sorted(self.durations_ms.items())},
        }
        if include_annotations:
            out["annotations"] = dict(self.annotations)
        return out

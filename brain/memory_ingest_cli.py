from __future__ import annotations

import argparse
import time

from .config import settings
from .k8s_client import K8sClient
from .memory.ingest import ingest_cluster_snapshot
from .trace import TraceRecorder


def run_once(namespace: str, kinds: list[str], limit_per_kind: int) -> int:
    k8s = K8sClient()
    trace = TraceRecorder()
    with trace.span("memory_ingest"):
        stats = ingest_cluster_snapshot(
            k8s=k8s,
            cluster_context=k8s.context.name,
            run_id=settings.run_id,
            kinds=kinds,
            namespace=namespace,
            limit_per_kind=limit_per_kind,
            trace=trace,
        )
    print("Ingested memory snapshot:")
    for key, value in stats.items():
        print(f"- {key}: {value}")
    timing = trace.to_dict(include_annotations=False).get("timing_ms", {})
    if timing:
        print("Timing (ms):")
        for stage, ms in sorted(timing.items(), key=lambda kv: kv[1], reverse=True):
            print(f"- {stage}: {ms}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest cluster state into semantic memory")
    parser.add_argument("--watch", action="store_true", help="Run continuously with an interval")
    parser.add_argument("--interval", type=int, default=settings.ingest_interval, help="Watch interval in seconds")
    parser.add_argument("--namespace", default="*", help="Namespace scope (`*` for all)")
    parser.add_argument(
        "--kinds",
        default="Namespace,Pod,Deployment,Service,Event,ConfigMap,Secret",
        help="Comma-separated kind list",
    )
    parser.add_argument("--limit-per-kind", type=int, default=100, help="Max resources per kind per cycle")
    args = parser.parse_args()

    kinds = [k.strip() for k in str(args.kinds or "").split(",") if k.strip()]
    namespace = None if args.namespace in {"", "*", "all"} else args.namespace
    namespace = "*" if namespace is None else namespace

    if not args.watch:
        return run_once(namespace, kinds, args.limit_per_kind)

    while True:
        try:
            run_once(namespace, kinds, args.limit_per_kind)
        except Exception as exc:  # pragma: no cover
            print(f"Ingest cycle failed: {exc}")
        time.sleep(max(1, int(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())


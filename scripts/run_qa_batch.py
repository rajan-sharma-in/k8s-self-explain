#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
import string
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests


NAMESPACES = [
    "default",
    "kube-system",
    "kube-public",
    "kube-node-lease",
    "demo-a",
    "demo-b",
    "demo-c",
    "demo-aiops",
    "ingress-nginx",
    "monitoring",
]

KINDS = [
    ("Pod", "pods"),
    ("Deployment", "deployments"),
    ("Service", "services"),
    ("Ingress", "ingresses"),
    ("IngressClass", "ingressclasses"),
    ("Namespace", "namespaces"),
    ("Node", "nodes"),
    ("ConfigMap", "configmaps"),
    ("Secret", "secrets"),
    ("DaemonSet", "daemonsets"),
    ("StatefulSet", "statefulsets"),
    ("Job", "jobs"),
    ("CronJob", "cronjobs"),
    ("PersistentVolumeClaim", "persistentvolumeclaims"),
    ("PersistentVolume", "persistentvolumes"),
    ("StorageClass", "storageclasses"),
    ("ReplicaSet", "replicasets"),
    ("Event", "events"),
]

NAMES = [
    "coredns",
    "kube-scheduler-kcd-demo-control-plane",
    "kube-controller-manager-kcd-demo-control-plane",
    "kube-apiserver-kcd-demo-control-plane",
    "etcd-kcd-demo-control-plane",
    "llm",
    "embed",
    "hello-a",
    "echo-b",
    "broken-c",
    "crash-pod",
    "web",
    "api",
    "worker",
]


def _pick_kind(rng: random.Random, include_cluster_scoped: bool = True) -> Tuple[str, str]:
    pool = list(KINDS)
    if not include_cluster_scoped:
        pool = [k for k in pool if k[0] not in {"Namespace", "Node", "IngressClass", "StorageClass", "PersistentVolume"}]
    return rng.choice(pool)


def _q_exists(rng: random.Random) -> str:
    kind, plural = _pick_kind(rng, include_cluster_scoped=True)
    ns = rng.choice(NAMESPACES)
    forms = [
        f"do we have any {plural}",
        f"is there any {plural}",
        f"check if {plural} exist",
        f"are there {plural} present",
        f"verify {plural} exists in cluster",
        f"do we have {kind}",
    ]
    q = rng.choice(forms)
    if kind not in {"Namespace", "Node", "IngressClass", "StorageClass", "PersistentVolume"} and rng.random() < 0.55:
        q += f" in namespace {ns}"
    return q


def _q_count(rng: random.Random) -> str:
    kind, plural = _pick_kind(rng, include_cluster_scoped=True)
    forms = [
        f"how many {plural} do we have",
        f"count {plural}",
        f"number of {plural} in cluster",
        f"total {plural} right now",
    ]
    q = rng.choice(forms)
    if kind == "Pod" and rng.random() < 0.5:
        q += " by namespace"
    if kind not in {"Namespace", "Node", "IngressClass", "StorageClass", "PersistentVolume"} and rng.random() < 0.35:
        q += f" in namespace {rng.choice(NAMESPACES)}"
    return q


def _q_list(rng: random.Random) -> str:
    kind, plural = _pick_kind(rng, include_cluster_scoped=True)
    q = rng.choice(
        [
            f"list all {plural}",
            f"show {plural}",
            f"share list of {plural}",
            f"which {plural} are running",
            f"get {plural} details",
        ]
    )
    if kind not in {"Namespace", "Node", "IngressClass", "StorageClass", "PersistentVolume"} and rng.random() < 0.45:
        q += f" in namespace {rng.choice(NAMESPACES)}"
    return q


def _q_describe(rng: random.Random) -> str:
    kind, plural = _pick_kind(rng, include_cluster_scoped=True)
    name = rng.choice(NAMES)
    qs = [
        f"describe {kind} {name}",
        f"show status of {kind} {name}",
        f"what is status of {kind} {name}",
        f"show {plural} status",
        f"explain rules and status for {plural}",
    ]
    q = rng.choice(qs)
    if kind not in {"Namespace", "Node", "IngressClass", "StorageClass", "PersistentVolume"} and rng.random() < 0.6 and "status" in q.lower() and name in q:
        q += f" in namespace {rng.choice(NAMESPACES)}"
    if kind == "Node" and rng.random() < 0.25:
        q = rng.choice(
            [
                "what ram is consumed by the nodes",
                "show node memory usage",
                "node ram consumption by node",
            ]
        )
    return q


def _q_diagnose(rng: random.Random) -> str:
    name = rng.choice(NAMES)
    ns = rng.choice(NAMESPACES)
    qs = [
        f"why pod {name} crashing",
        f"why is pod {name} failing",
        f"diagnose pod {name}",
        f"pod {name} restart loop root cause",
        f"why deployment {name} not ready",
        f"why service {name} has no external ip",
        f"why pod {name} pending scheduling",
        f"why image pull backoff for pod {name}",
        f"why mount error in pod {name}",
    ]
    q = rng.choice(qs)
    if "pod" in q or "deployment" in q or "service" in q:
        if rng.random() < 0.65:
            q += f" in {ns}"
    return q


def _q_diff(rng: random.Random) -> str:
    kind, _ = _pick_kind(rng, include_cluster_scoped=False)
    a = rng.choice(NAMES)
    b = rng.choice(NAMES)
    ns = rng.choice(NAMESPACES)
    return rng.choice(
        [
            f"what changed between {kind} {a} and {b} in namespace {ns}",
            f"diff {kind} {a} vs {b} in namespace {ns}",
            f"compare {kind} {a} and {b}",
        ]
    )


def _q_howto(rng: random.Random) -> str:
    return rng.choice(
        [
            "how to diagnose crashloopbackoff in kubernetes",
            "how do i debug imagepullbackoff",
            "how can i troubleshoot pending pods",
            "steps to investigate oomkilled pods",
            "how to check ingress routing issues",
            "how to detect rbac denied for logs",
            "what do you need installed to diagnose issues better",
            "show capability coverage and prerequisites",
            "what is missing for better diagnosis",
            "how to troubleshoot aks node pressure",
            "aks pod not scheduling how to debug",
            "aks ingress not working troubleshooting steps",
        ]
    )


def _q_relation(rng: random.Random) -> str:
    return rng.choice(
        [
            "do we have any namespace that does not have pods ?",
            "which namespaces have zero pods",
            "find namespaces without any running pods",
            "namespaces with no workloads",
            "which services do not have endpoints",
            "which deployments have zero ready replicas",
        ]
    )


def generate_questions(count: int, seed: int) -> List[str]:
    rng = random.Random(seed)
    builders = [
        ("exists", 0.15, _q_exists),
        ("count", 0.14, _q_count),
        ("list", 0.18, _q_list),
        ("describe", 0.14, _q_describe),
        ("diagnose", 0.16, _q_diagnose),
        ("diff", 0.07, _q_diff),
        ("howto", 0.08, _q_howto),
        ("relation", 0.08, _q_relation),
    ]
    choices = [b[0] for b in builders]
    weights = [b[1] for b in builders]
    fn_map = {b[0]: b[2] for b in builders}

    questions: List[str] = []
    for _ in range(count):
        lane = rng.choices(choices, weights=weights, k=1)[0]
        q = fn_map[lane](rng).strip()
        if rng.random() < 0.08:
            q += rng.choice([" now", " today", " currently", " asap"])
        if rng.random() < 0.05:
            q = q.replace("namespace", "ns")
        if rng.random() < 0.03:
            q = q + " " + rng.choice(["?", "??", "please", "pls"])
        questions.append(q)
    return questions


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _line_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8") as f:
        return sum(1 for _ in f)


def run_batch(args: argparse.Namespace) -> int:
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    q_path = Path(args.questions_file)
    progress_path = Path(args.progress_file)
    summary_path = Path(args.summary_file)

    questions = generate_questions(args.count, args.seed)
    with q_path.open("w", encoding="utf-8") as qf:
        for idx, q in enumerate(questions, start=1):
            qf.write(json.dumps({"id": idx, "question": q}, ensure_ascii=True) + "\n")

    start_idx = 0
    if args.resume:
        start_idx = min(_line_count(out_path), args.count)

    session = requests.Session()

    # Preflight endpoint readiness.
    health_url = args.health_endpoint
    if not health_url:
        base = args.endpoint.rsplit("/", 1)[0]
        health_url = f"{base}/healthz"
    ready = False
    for _ in range(max(args.health_retries, 1)):
        try:
            r = session.get(health_url, timeout=max(min(args.timeout_s / 3.0, 5.0), 0.5))
            if r.status_code < 500:
                ready = True
                break
        except Exception:
            pass
        time.sleep(args.health_wait_s)
    if not ready:
        summary_path.write_text(
            json.dumps(
                {
                    "ts_utc": _now_iso(),
                    "error": f"endpoint not ready: {args.endpoint}",
                    "health_url": health_url,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return 2

    delay_s = max(args.min_delay_s, 0.0)
    success = 0
    failed = 0
    mode_counter: Counter[str] = Counter()
    template_counter: Counter[str] = Counter()
    lats: List[float] = []
    started = time.time()

    with out_path.open("a", encoding="utf-8") as out:
        for i in range(start_idx, args.count):
            q = questions[i]
            record: Dict[str, Any] = {
                "id": i + 1,
                "question": q,
                "ts_utc": _now_iso(),
                "status_code": None,
                "ok": False,
                "latency_ms": None,
                "selection_mode": None,
                "template_id": None,
                "lane": None,
                "claim": None,
                "selection_error": None,
                "error": None,
            }

            attempt = 0
            resp_json: Dict[str, Any] | None = None
            status_code: int | None = None
            latency_ms = None
            while attempt <= args.retries:
                attempt += 1
                req_started = time.perf_counter()
                try:
                    resp = session.post(
                        args.endpoint,
                        json={"q": q},
                        timeout=args.timeout_s,
                    )
                    latency_ms = (time.perf_counter() - req_started) * 1000.0
                    status_code = resp.status_code
                    resp_json = resp.json()
                    llm_mode = (resp_json.get("selection") or {}).get("mode") if isinstance(resp_json, dict) else None
                    need_retry_for_llm = bool(args.require_llm and status_code == 200 and llm_mode != "llm")
                    if status_code < 500 and not need_retry_for_llm:
                        break
                    if need_retry_for_llm:
                        record["selection_error"] = f"selection_mode={llm_mode or 'unknown'}"
                except Exception as exc:
                    latency_ms = (time.perf_counter() - req_started) * 1000.0
                    record["error"] = str(exc)
                if attempt <= args.retries:
                    time.sleep(min(2.0 * attempt, 6.0))

            record["status_code"] = status_code
            record["latency_ms"] = round(float(latency_ms or 0.0), 2)

            if resp_json is not None:
                sel = resp_json.get("selection") or {}
                record["selection_mode"] = sel.get("mode")
                record["template_id"] = sel.get("template_id")
                record["lane"] = resp_json.get("lane")
                record["claim"] = resp_json.get("claim")
                record["selection_error"] = sel.get("llm_error")
                record["error"] = record["error"] or resp_json.get("error")
                if status_code == 200:
                    if args.require_llm and record["selection_mode"] != "llm":
                        record["ok"] = False
                        record["error"] = record["error"] or f"require_llm unmet: selection_mode={record['selection_mode'] or 'unknown'}"
                    else:
                        record["ok"] = True
            else:
                record["error"] = record["error"] or "request_failed_no_response"

            out.write(json.dumps(record, ensure_ascii=True) + "\n")
            out.flush()

            if record["ok"]:
                success += 1
            else:
                failed += 1
            if record["selection_mode"]:
                mode_counter[str(record["selection_mode"])] += 1
            if record["template_id"]:
                template_counter[str(record["template_id"])] += 1
            lats.append(float(record["latency_ms"] or 0.0))

            # Adaptive pacing to avoid brute-force behavior.
            if not record["ok"] or (status_code is not None and status_code >= 429):
                delay_s = min(args.max_delay_s, max(delay_s * 1.35, args.min_delay_s + 0.25))
            elif float(record["latency_ms"] or 0.0) > 10000:
                delay_s = min(args.max_delay_s, delay_s * 1.15)
            elif float(record["latency_ms"] or 0.0) < 2500 and delay_s > args.min_delay_s:
                delay_s = max(args.min_delay_s, delay_s * 0.95)

            if (i + 1) % args.progress_every == 0 or i + 1 == args.count:
                elapsed = max(time.time() - started, 1e-9)
                done = i + 1
                rps = done / elapsed
                eta_s = (args.count - done) / max(rps, 1e-9)
                progress = {
                    "ts_utc": _now_iso(),
                    "endpoint": args.endpoint,
                    "total": args.count,
                    "completed": done,
                    "success": success,
                    "failed": failed,
                    "selection_modes": dict(mode_counter),
                    "top_templates": template_counter.most_common(12),
                    "avg_latency_ms": round(sum(lats) / max(len(lats), 1), 2),
                    "p95_latency_ms": round(sorted(lats)[max(int(len(lats) * 0.95) - 1, 0)], 2) if lats else 0.0,
                    "adaptive_delay_s": round(delay_s, 3),
                    "throughput_rps": round(rps, 3),
                    "eta_seconds": int(eta_s),
                    "output_file": str(out_path),
                    "questions_file": str(q_path),
                }
                progress_path.write_text(json.dumps(progress, indent=2), encoding="utf-8")

            time.sleep(delay_s + random.random() * args.jitter_s)

    elapsed = time.time() - started
    summary = {
        "ts_utc": _now_iso(),
        "endpoint": args.endpoint,
        "total": args.count,
        "started_from": start_idx + 1 if start_idx < args.count else args.count,
        "success": success,
        "failed": failed,
        "selection_modes": dict(mode_counter),
        "top_templates": template_counter.most_common(20),
        "elapsed_seconds": round(elapsed, 2),
        "avg_latency_ms": round(sum(lats) / max(len(lats), 1), 2) if lats else 0.0,
        "p95_latency_ms": round(sorted(lats)[max(int(len(lats) * 0.95) - 1, 0)], 2) if lats else 0.0,
        "output_file": str(out_path),
        "questions_file": str(q_path),
        "progress_file": str(progress_path),
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Throttled QA batch runner for /ask.")
    parser.add_argument("--endpoint", default="http://localhost:7007/ask")
    parser.add_argument("--count", type=int, default=9000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", default="artifacts/qa_9000_results.jsonl")
    parser.add_argument("--questions-file", default="artifacts/qa_9000_questions.jsonl")
    parser.add_argument("--progress-file", default="artifacts/qa_9000_progress.json")
    parser.add_argument("--summary-file", default="artifacts/qa_9000_summary.json")
    parser.add_argument("--timeout-s", type=float, default=45.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--require-llm", action="store_true", help="Retry until selection.mode == llm (or retries exhausted).")
    parser.add_argument("--min-delay-s", type=float, default=0.35)
    parser.add_argument("--max-delay-s", type=float, default=3.0)
    parser.add_argument("--jitter-s", type=float, default=0.12)
    parser.add_argument("--progress-every", type=int, default=50)
    parser.add_argument("--health-endpoint", default="")
    parser.add_argument("--health-retries", type=int, default=30)
    parser.add_argument("--health-wait-s", type=float, default=1.0)
    parser.add_argument("--resume", action="store_true", default=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    return run_batch(args)


if __name__ == "__main__":
    raise SystemExit(main())

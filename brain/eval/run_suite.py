from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib import request

from ..capability_model import ClusterCapabilityModel
from ..catalog import ClusterCatalog
from ..config import settings
from ..k8s_client import K8sClient
from ..pipeline import run as run_pipeline
from .oracles import compare_answer_to_truth, compute_truth


DEFAULT_QUESTIONS = Path(__file__).with_name("questions.json")


@dataclass
class EvalContext:
    k8s: K8sClient
    capability_model: ClusterCapabilityModel
    catalog_snapshot: Any


def _load_cases(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text())
    if not isinstance(payload, list):
        raise ValueError(f"Expected question list at {path}")
    return [dict(row) for row in payload]


def _call_http(question: str, base_url: str, timeout_s: float = 30.0) -> Dict[str, Any]:
    url = base_url.rstrip("/") + "/ask?debug=1"
    body = json.dumps({"question": question}).encode("utf-8")
    req = request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def _run_case_direct(question: str, ctx: EvalContext) -> Dict[str, Any]:
    result = run_pipeline(
        question,
        k8s=ctx.k8s,
        capability_model=ctx.capability_model,
        catalog_snapshot=ctx.catalog_snapshot,
    )
    final = result.get("final")
    answer_data = getattr(final, "answer_data", {}) if final is not None else {}
    claim = getattr(final, "claim", "") if final is not None else ""
    return {
        "selection": result.get("selection") or {},
        "lane": getattr(final, "lane", result.get("selection", {}).get("template_id", "")),
        "claim": claim,
        "answer_data": answer_data if isinstance(answer_data, dict) else {},
        "gaps": list(getattr(result.get("execution"), "all_gaps", []) or []),
        "timing_ms": result.get("timing_ms") or {},
        "trace": result.get("trace") or {},
    }


def _run_case_http(question: str, base_url: str) -> Dict[str, Any]:
    payload = _call_http(question, base_url=base_url)
    return {
        "selection": payload.get("selection") or {},
        "lane": payload.get("lane"),
        "claim": payload.get("claim") or "",
        "answer_data": payload.get("answer_data") if isinstance(payload.get("answer_data"), dict) else {},
        "gaps": payload.get("gaps") if isinstance(payload.get("gaps"), list) else [],
        "timing_ms": payload.get("timing_ms") if isinstance(payload.get("timing_ms"), dict) else {},
        "trace": payload.get("trace") if isinstance(payload.get("trace"), dict) else {},
    }


def _evaluate_case(
    case: Dict[str, Any],
    *,
    run_payload: Dict[str, Any],
    k8s: K8sClient,
) -> Dict[str, Any]:
    failures: List[str] = []
    notes: List[str] = []
    selected_template = str((run_payload.get("selection") or {}).get("template_id") or "")
    allowed = [str(t) for t in list(case.get("allowed_templates") or [])]
    if allowed and selected_template not in allowed:
        failures.append("wrong_template")

    answer_data = run_payload.get("answer_data") if isinstance(run_payload.get("answer_data"), dict) else {}
    if not isinstance(answer_data, dict):
        failures.append("schema_error")
        answer_data = {}

    oracle_type = str(case.get("oracle_type") or "none")
    truth = compute_truth(oracle_type, k8s=k8s, case=case)
    answer_ok, answer_diff = compare_answer_to_truth(oracle_type, answer_data, truth)
    if not answer_ok:
        failures.append("wrong_count")
        notes.append(json.dumps(answer_diff, sort_keys=True))

    claim = str(run_payload.get("claim") or "")
    if "insufficient evidence" in claim.lower() and truth and not truth.get("skip"):
        failures.append("missing_gap")

    status = "PASS" if not failures else "FAIL"
    return {
        "id": case.get("id"),
        "text": case.get("text"),
        "group": case.get("group"),
        "expected_intent": case.get("expected_intent"),
        "allowed_templates": allowed,
        "selected_template": selected_template,
        "status": status,
        "failure_types": sorted(set(failures)),
        "oracle_type": oracle_type,
        "truth_data": truth,
        "answer_data": answer_data,
        "claim": claim,
        "lane": run_payload.get("lane"),
        "timing_ms": run_payload.get("timing_ms") or {},
        "trace_total_ms": ((run_payload.get("trace") or {}).get("total_ms")),
        "notes": notes,
    }


def _write_outputs(out_dir: Path, rows: List[Dict[str, Any]], summary: Dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cases_path = out_dir / "cases.jsonl"
    with cases_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))

    report_lines = [
        "# Eval Report",
        "",
        f"- total_cases: {summary.get('total_cases')}",
        f"- pass_cases: {summary.get('pass_cases')}",
        f"- fail_cases: {summary.get('fail_cases')}",
        f"- pass_rate: {summary.get('pass_rate'):.4f}",
        f"- threshold: {summary.get('pass_threshold'):.4f}",
        f"- deterministic_mode: {summary.get('deterministic_mode')}",
        "",
        "## Failure Types",
    ]
    fail_types = summary.get("failure_types") or {}
    if fail_types:
        for key, val in sorted(fail_types.items(), key=lambda kv: kv[0]):
            report_lines.append(f"- {key}: {val}")
    else:
        report_lines.append("- none")
    report_lines += ["", "## Example Fails"]
    failed = [row for row in rows if row.get("status") == "FAIL"][:20]
    if failed:
        for row in failed:
            report_lines.append(
                f"- {row.get('id')}: template={row.get('selected_template')} failures={row.get('failure_types')} question={row.get('text')}"
            )
    else:
        report_lines.append("- none")
    (out_dir / "report.md").write_text("\n".join(report_lines) + "\n")


def run_eval_suite(
    *,
    questions_path: Path = DEFAULT_QUESTIONS,
    via_http: bool = False,
    base_url: str = "http://127.0.0.1:7007",
    pass_threshold: float = 0.98,
    deterministic: bool = True,
    output_dir: Optional[Path] = None,
    max_cases: Optional[int] = None,
) -> Tuple[Dict[str, Any], Path]:
    started = time.time()
    rows: List[Dict[str, Any]] = []
    cases = _load_cases(questions_path)
    if max_cases is not None:
        cases = cases[: max(int(max_cases), 0)]

    if deterministic:
        settings.llm_selector_provider = "none"

    k8s = K8sClient()
    catalog = ClusterCatalog()
    catalog.refresh(k8s, scope="*")
    snapshot = catalog.snapshot_summary()
    capability_model = ClusterCapabilityModel.from_k8s(k8s)
    ctx = EvalContext(k8s=k8s, capability_model=capability_model, catalog_snapshot=snapshot)

    for case in cases:
        question = str(case.get("text") or "").strip()
        if not question:
            continue
        try:
            run_payload = _run_case_http(question, base_url) if via_http else _run_case_direct(question, ctx)
            row = _evaluate_case(case, run_payload=run_payload, k8s=k8s)
        except Exception as exc:  # pragma: no cover - defensive for eval runs
            row = {
                "id": case.get("id"),
                "text": question,
                "status": "FAIL",
                "failure_types": ["execution_error"],
                "error": str(exc),
            }
        rows.append(row)

    total = len(rows)
    pass_rows = [r for r in rows if r.get("status") == "PASS"]
    fail_rows = [r for r in rows if r.get("status") == "FAIL"]
    fail_types: Dict[str, int] = {}
    for row in fail_rows:
        for token in row.get("failure_types") or []:
            fail_types[token] = fail_types.get(token, 0) + 1
    pass_rate = (len(pass_rows) / total) if total else 0.0
    summary = {
        "total_cases": total,
        "pass_cases": len(pass_rows),
        "fail_cases": len(fail_rows),
        "pass_rate": pass_rate,
        "pass_threshold": float(pass_threshold),
        "deterministic_mode": bool(deterministic),
        "via_http": bool(via_http),
        "base_url": base_url,
        "duration_s": round(time.time() - started, 2),
        "failure_types": fail_types,
    }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = output_dir or (Path("artifacts") / "eval" / stamp)
    _write_outputs(out_dir, rows, summary)
    return summary, out_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic evaluation suite for k8s-self-explain.")
    parser.add_argument("--questions", default=str(DEFAULT_QUESTIONS), help="Path to questions json.")
    parser.add_argument("--via-http", action="store_true", help="Call /ask endpoint instead of direct pipeline.")
    parser.add_argument("--base-url", default="http://127.0.0.1:7007", help="API base URL when --via-http is set.")
    parser.add_argument("--threshold", type=float, default=0.98, help="Required pass rate.")
    parser.add_argument("--llm", action="store_true", help="Enable configured LLM selector instead of deterministic mode.")
    parser.add_argument("--max-cases", type=int, default=None, help="Limit cases for smoke runs.")
    args = parser.parse_args()

    summary, out_dir = run_eval_suite(
        questions_path=Path(args.questions),
        via_http=bool(args.via_http),
        base_url=args.base_url,
        pass_threshold=float(args.threshold),
        deterministic=not bool(args.llm),
        max_cases=args.max_cases,
    )
    print(json.dumps({"summary": summary, "artifacts": str(out_dir)}, indent=2, sort_keys=True))
    return 0 if float(summary.get("pass_rate") or 0.0) >= float(summary.get("pass_threshold") or 0.98) else 1


if __name__ == "__main__":
    raise SystemExit(main())

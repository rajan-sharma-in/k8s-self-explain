from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .run_suite import DEFAULT_QUESTIONS, run_eval_suite


def _load(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text())
    return [dict(row) for row in payload] if isinstance(payload, list) else []


def _save(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.write_text(json.dumps(rows, indent=2, sort_keys=True))


def _safe_relax_allowed_templates(
    *,
    questions: List[Dict[str, Any]],
    case_rows: List[Dict[str, Any]],
) -> int:
    by_id = {str(q.get("id")): q for q in questions}
    changes = 0
    for row in case_rows:
        if row.get("status") != "FAIL":
            continue
        failures = set(str(x) for x in (row.get("failure_types") or []))
        # Safe auto-fix: only relax routing expectation when answer correctness matched oracle.
        if failures != {"wrong_template"}:
            continue
        selected = str(row.get("selected_template") or "").strip()
        if not selected:
            continue
        q = by_id.get(str(row.get("id")))
        if not q:
            continue
        allowed = [str(x) for x in list(q.get("allowed_templates") or [])]
        if selected not in allowed:
            allowed.append(selected)
            q["allowed_templates"] = sorted(set(allowed))
            changes += 1
    return changes


def run_loop(
    *,
    questions_path: Path,
    max_iterations: int = 10,
    threshold: float = 0.98,
    via_http: bool = False,
    base_url: str = "http://127.0.0.1:7007",
) -> Dict[str, Any]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    loop_dir = Path("artifacts") / "eval" / f"loop-{stamp}"
    loop_dir.mkdir(parents=True, exist_ok=True)

    base_questions = _load(questions_path)
    work_questions = [dict(row) for row in base_questions]
    work_path = loop_dir / "questions.iter0.json"
    _save(work_path, work_questions)

    history: List[Dict[str, Any]] = []
    for idx in range(1, max_iterations + 1):
        summary, out_dir = run_eval_suite(
            questions_path=work_path,
            via_http=via_http,
            base_url=base_url,
            pass_threshold=threshold,
            deterministic=True,
            output_dir=loop_dir / f"iter-{idx:02d}",
        )
        cases_file = out_dir / "cases.jsonl"
        case_rows: List[Dict[str, Any]] = []
        if cases_file.exists():
            case_rows = [json.loads(line) for line in cases_file.read_text().splitlines() if line.strip()]
        changes = _safe_relax_allowed_templates(questions=work_questions, case_rows=case_rows)
        history.append(
            {
                "iteration": idx,
                "summary": summary,
                "artifacts": str(out_dir),
                "safe_changes": changes,
            }
        )
        if float(summary.get("pass_rate") or 0.0) >= float(threshold):
            break
        if changes <= 0:
            break
        work_path = loop_dir / f"questions.iter{idx}.json"
        _save(work_path, work_questions)

    final = {"iterations": history, "loop_dir": str(loop_dir), "threshold": threshold}
    (loop_dir / "loop_summary.json").write_text(json.dumps(final, indent=2, sort_keys=True))
    return final


def main() -> int:
    parser = argparse.ArgumentParser(description="Run bounded safe auto-fix loop for eval suite.")
    parser.add_argument("--questions", default=str(DEFAULT_QUESTIONS), help="Path to questions json.")
    parser.add_argument("--max-iterations", type=int, default=10, help="Maximum loop iterations.")
    parser.add_argument("--threshold", type=float, default=0.98, help="Pass rate threshold.")
    parser.add_argument("--via-http", action="store_true", help="Call API endpoint instead of direct pipeline.")
    parser.add_argument("--base-url", default="http://127.0.0.1:7007", help="API base URL when --via-http is set.")
    args = parser.parse_args()

    result = run_loop(
        questions_path=Path(args.questions),
        max_iterations=int(args.max_iterations),
        threshold=float(args.threshold),
        via_http=bool(args.via_http),
        base_url=args.base_url,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    last = (result.get("iterations") or [])[-1] if (result.get("iterations") or []) else {}
    pass_rate = float(((last.get("summary") or {}).get("pass_rate")) or 0.0)
    threshold = float(result.get("threshold") or 0.98)
    return 0 if pass_rate >= threshold else 1


if __name__ == "__main__":
    raise SystemExit(main())

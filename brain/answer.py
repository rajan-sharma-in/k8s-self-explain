from __future__ import annotations

from typing import Any, Dict, List

from .pipeline import run


def _legacy_evidence_rows(evidence_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for item in evidence_items:
        subject = item.get("subject") or {}
        rows.append(
            {
                "kind": subject.get("kind") or item.get("type", "unknown"),
                "name": subject.get("name") or "unknown",
                "namespace": subject.get("namespace") or "<cluster>",
                "score": 1.0,
                "snippet": item.get("content", ""),
                "evidence_id": item.get("evidence_id"),
            }
        )
    return rows


class AnswerEngine:
    """
    Legacy compatibility wrapper.
    Canonical execution is delegated to Objective -> Plan -> Execute -> Reflect.
    """

    def ask(self, question: str) -> dict:
        result = run(question)
        objective = result["objective"]
        execution = result["execution"]
        final = result["final"]

        plans = [p.model_dump() for p in execution.plans]
        evidence_items = execution.all_evidence
        legacy_evidence = _legacy_evidence_rows(evidence_items)
        plan_steps = [step["step_type"] for p in plans for step in p.get("steps", [])]

        return {
            "plan": plan_steps,
            "answer": final.claim,
            "evidence": legacy_evidence,
            "objective": objective.model_dump(),
            "plans": plans,
            "evidence_refs": final.evidence_refs,
            "missing": final.missing_context,
            "next_steps": final.next_steps,
            "verify_commands": final.verify_commands,
            "gaps": execution.all_gaps,
            "lane": final.lane,
            "legacy_intent": result["legacy_intent"],
        }

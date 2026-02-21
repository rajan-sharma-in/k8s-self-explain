from __future__ import annotations

from enum import Enum
from typing import List


class Intent(str, Enum):
    inventory = "inventory"
    describe = "describe"
    explain = "explain"
    change = "change"
    howto = "howto"
    unknown = "unknown"


class IntentResult:
    def __init__(self, intent: Intent, confidence: float, reasons: List[str]):
        self.intent = intent
        self.confidence = confidence
        self.reasons = reasons


def classify(question: str) -> IntentResult:
    q = question.lower()
    reasons = []
    intent = Intent.unknown

    explain_match = any(w in q for w in ["why", "what's wrong", "wrong", "issue", "error", "failing", "crash"])
    if explain_match:
        intent = Intent.explain
        reasons.append("explain/debug phrasing")
    elif any(phrase in q for phrase in ["how many", "list", "show all", "count", "summary of"]):
        intent = Intent.inventory
        reasons.append("contains inventory keywords")
    elif any(q.startswith(prefix) for prefix in ["describe", "what is", "tell me about", "details of"]):
        intent = Intent.describe
        reasons.append("describe-style phrasing")
    elif any(w in q for w in ["change", "update", "patch", "modify", "scale"]):
        intent = Intent.change
        reasons.append("change intent keywords")
    elif "how to" in q or q.startswith("how "):
        intent = Intent.howto
        reasons.append("how-to phrasing")
    else:
        reasons.append("no rule matched; default unknown")
    confidence = 0.6 if intent != Intent.unknown else 0.2
    return IntentResult(intent=intent, confidence=confidence, reasons=reasons)

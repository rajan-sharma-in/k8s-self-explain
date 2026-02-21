from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


InputTypeLiteral = Literal["QUESTION", "LOGS", "KUBECTL_OUTPUT", "YAML", "MIXED"]
IntentLiteral = Literal[
    "INVENTORY_COUNT",
    "INVENTORY_LIST",
    "DIAGNOSE",
    "DERIVED",
    "SEMANTIC_SEARCH",
    "HOWTO",
    "UNKNOWN",
]
SeverityLiteral = Literal["INFO", "WARN", "BLOCK"]


class Contradiction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str
    message: str
    severity: SeverityLiteral
    suggested_templates: List[str] = Field(default_factory=list)
    preserve_kind: bool = True


class CandidateRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str
    params: Dict[str, Any] = Field(default_factory=dict)
    score: float = 0.0
    reasons: List[str] = Field(default_factory=list)


class NormalizedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw: str
    input_type: InputTypeLiteral
    primary_kind: Optional[str] = None
    intent: IntentLiteral = "UNKNOWN"
    confidence: float = 0.0
    derived_template_id: Optional[str] = None
    params: Dict[str, Any] = Field(default_factory=dict)
    contradictions: List[Contradiction] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)

    candidate_routes: List[CandidateRoute] = Field(default_factory=list)
    deterministic_high_confidence: bool = False
    ambiguous: bool = False

from __future__ import annotations

import re
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .capability_model import ClusterCapabilityModel
from .catalog import CatalogSnapshot


class ObjectiveOperation(str, Enum):
    EXISTS = "EXISTS"
    COUNT = "COUNT"
    LIST = "LIST"
    DESCRIBE = "DESCRIBE"
    DIAGNOSE = "DIAGNOSE"
    DIFF = "DIFF"
    HOWTO = "HOWTO"
    CAPABILITIES = "CAPABILITIES"
    SEMANTIC_SEARCH = "SEMANTIC_SEARCH"


class OutputContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exact_required: bool = False
    cite_required: bool = True
    must_report_missing: bool = True


class ObjectiveScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: Optional[str] = None
    name: Optional[str] = None
    cluster_wide: bool = True


class Objective(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: ObjectiveOperation
    target_kinds: List[str] = Field(default_factory=list)
    scope: ObjectiveScope = Field(default_factory=ObjectiveScope)
    constraints: Dict[str, object] = Field(default_factory=dict)
    output_contract: OutputContract = Field(default_factory=OutputContract)
    question: str
    normalized_question: str


_KIND_PHRASE_HINTS = [
    "ingress class",
    "ingress classes",
    "cron job",
    "cron jobs",
    "stateful set",
    "stateful sets",
    "daemon set",
    "daemon sets",
]

_EXPLICIT_KIND_TOKENS = {
    "service": "Service",
    "services": "Service",
    "svc": "Service",
    "pod": "Pod",
    "pods": "Pod",
    "deployment": "Deployment",
    "deployments": "Deployment",
    "namespace": "Namespace",
    "namespaces": "Namespace",
    "ingress": "Ingress",
    "ingresses": "Ingress",
    "secret": "Secret",
    "secrets": "Secret",
    "event": "Event",
    "events": "Event",
}

_NAMESPACE_STOPWORDS = {
    "we",
    "i",
    "you",
    "they",
    "he",
    "she",
    "it",
    "our",
    "my",
    "your",
    "their",
    "all",
    "any",
}


def _detect_operation(question: str) -> ObjectiveOperation:
    q = question.lower().strip()
    if any(
        t in q
        for t in [
            "search memory",
            "what do we know about",
            "have we seen",
            "similar incident",
            "history of",
            "search history",
        ]
    ):
        return ObjectiveOperation.SEMANTIC_SEARCH
    if any(
        t in q
        for t in [
            "what do you need installed",
            "diagnose issues better",
            "prerequisite",
            "cluster prerequisites",
            "capabilities report",
            "coverage report",
            "what is missing for diagnosis",
        ]
    ):
        return ObjectiveOperation.CAPABILITIES
    if any(t in q for t in ["how to", "how do i", "how can i", "steps to", "runbook"]):
        return ObjectiveOperation.HOWTO
    if any(
        t in q
        for t in [
            "do we have",
            "do we any",
            "have we got",
            "is there",
            "are there",
            "exists",
            "exist",
            "present",
        ]
    ):
        return ObjectiveOperation.EXISTS
    if any(t in q for t in [" diff ", "difference", "compare", "vs ", " versus "]):
        return ObjectiveOperation.DIFF
    if any(t in q for t in ["how many", "count", "number of", "total "]):
        return ObjectiveOperation.COUNT
    if any(t in q for t in ["why", "failing", "failed", "error", "issue", "not working", "backoff", "crash"]):
        return ObjectiveOperation.DIAGNOSE
    if any(t in q for t in ["does ", "present?"]):
        return ObjectiveOperation.EXISTS
    if any(t in q for t in ["describe", "details", "what is", "show status", "status of"]):
        return ObjectiveOperation.DESCRIBE
    if any(t in q for t in ["list", "show all", "which", "what are"]):
        return ObjectiveOperation.LIST
    return ObjectiveOperation.DESCRIBE


def _extract_namespace(question: str, catalog: Optional[CatalogSnapshot]) -> Optional[str]:
    del catalog  # Deterministic fallback only accepts explicit namespace phrases.
    q = question.strip()
    patterns = [
        r"\bnamespace\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b",
        r"\bns\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b",
        r"\bin\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\s+namespace\b",
        r"\bnamespace\s*:\s*([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b",
        r"\bns\s*:\s*([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b",
        r"(?:^|\s)-n\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b",
    ]
    for pat in patterns:
        match = re.search(pat, q, flags=re.IGNORECASE)
        if match:
            token = match.group(1)
            if token and token.lower() not in _NAMESPACE_STOPWORDS:
                return token
    return None


def _extract_name(question: str) -> Optional[str]:
    # "why <name> restarting/crashing" style.
    diag_match = re.search(
        r"\bwhy\s+([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\s+(?:is\s+)?(?:restarting|restart(?:ed|ing|s)?|crashing|failing|failed)\b",
        question,
        flags=re.IGNORECASE,
    )
    if diag_match:
        return diag_match.group(1)

    quote_match = re.search(r"[\"']([a-z0-9]([-a-z0-9.]*[a-z0-9])?)[\"']", question, flags=re.IGNORECASE)
    if quote_match:
        return quote_match.group(1)

    name_patterns = [
        r"\b(?:named|name|called)\s+([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b",
        r"\b(?:pod|deployment|service|ingress|job|cronjob|daemonset|statefulset|node|configmap)/([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b",
        r"\b(?:pod|deployment|service|ingress|job|cronjob|daemonset|statefulset|node|configmap)\s+([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b",
    ]
    for pat in name_patterns:
        match = re.search(pat, question, flags=re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def _extract_candidate_names(question: str) -> List[str]:
    out: List[str] = []
    for m in re.finditer(r"\b([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b", question, flags=re.IGNORECASE):
        token = m.group(1)
        lower = token.lower()
        if lower in {
            "and",
            "or",
            "vs",
            "versus",
            "compare",
            "diff",
            "difference",
            "status",
            "rules",
            "pod",
            "service",
            "deployment",
            "ingress",
            "namespace",
            "ns",
            "the",
            "a",
            "an",
            "in",
            "of",
            "to",
        }:
            continue
        if len(token) >= 3:
            out.append(token)
    deduped: List[str] = []
    seen = set()
    for token in out:
        if token in seen:
            continue
        seen.add(token)
        deduped.append(token)
    return deduped


def _extract_target_kinds(question: str, capability_model: ClusterCapabilityModel) -> List[str]:
    q = question.lower()
    found: List[str] = []

    # Preserve the first explicit noun mention if present.
    explicit_matches = list(
        re.finditer(
            r"\b(service|services|svc|pod|pods|deployment|deployments|namespace|namespaces|ingress|ingresses|secret|secrets|event|events)\b",
            q,
            flags=re.IGNORECASE,
        )
    )
    if explicit_matches:
        first_token = str(explicit_matches[0].group(1) or "").lower()
        explicit_kind = _EXPLICIT_KIND_TOKENS.get(first_token)
        if explicit_kind:
            resolved_explicit = capability_model.resolve_kind_aliases(explicit_kind) or explicit_kind
            if resolved_explicit not in found:
                found.append(resolved_explicit)

    # First pass for well-known multi-word aliases.
    for phrase in _KIND_PHRASE_HINTS:
        if phrase in q:
            resolved = capability_model.resolve_kind_aliases(phrase.replace(" ", ""))
            if not resolved:
                resolved = capability_model.resolve_kind_aliases(phrase)
            if resolved and resolved not in found:
                found.append(resolved)

    # Alias scan over discovery-built alias table.
    for alias in sorted(capability_model.kind_aliases.keys(), key=len, reverse=True):
        if len(alias) < 2:
            continue
        if f" {alias} " in f" {q} ":
            resolved = capability_model.resolve_kind_aliases(alias)
            if resolved and resolved not in found:
                found.append(resolved)

    if not found:
        explicit = re.search(r"\bkind\s+([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b", q, flags=re.IGNORECASE)
        if explicit:
            found.append(explicit.group(1))

    if not found:
        # Diagnosis defaults to Pod when no explicit kind is mentioned.
        if any(t in q for t in ["crash", "oom", "imagepull", "backoff", "pending"]):
            pod_kind = capability_model.resolve_kind_aliases("pod") or "Pod"
            found.append(pod_kind)

    return found


def extract_objective(
    question: str,
    capability_model: ClusterCapabilityModel,
    catalog: Optional[CatalogSnapshot] = None,
) -> Objective:
    normalized = " ".join(question.strip().lower().split())
    operation = _detect_operation(normalized)
    target_kinds = _extract_target_kinds(normalized, capability_model)
    if operation == ObjectiveOperation.DIAGNOSE and not target_kinds:
        pod_kind = capability_model.resolve_kind_aliases("pod") or "Pod"
        target_kinds = [pod_kind]
    namespace = _extract_namespace(question, catalog)
    name = _extract_name(question)

    asks_rules = "rules" in normalized or "rule" in normalized
    asks_status = "status" in normalized
    groupby: Optional[str] = None
    if any(t in normalized for t in ["each namespace", "per namespace", "by namespace"]):
        groupby = "namespace"
    candidate_names = _extract_candidate_names(question)
    capability_report = operation == ObjectiveOperation.CAPABILITIES

    constraints: Dict[str, object] = {
        "asks_rules": asks_rules,
        "asks_status": asks_status,
        "has_explicit_name": bool(name),
        "candidate_names": candidate_names,
        "groupby": groupby,
        "capability_report": capability_report,
        "raw_question": question,
    }

    output_contract = OutputContract(
        exact_required=operation in {ObjectiveOperation.EXISTS, ObjectiveOperation.COUNT, ObjectiveOperation.DIFF},
        cite_required=True,
        must_report_missing=True,
    )
    scope = ObjectiveScope(namespace=namespace, name=name, cluster_wide=namespace is None)

    return Objective(
        operation=operation,
        target_kinds=target_kinds,
        scope=scope,
        constraints=constraints,
        output_contract=output_contract,
        question=question,
        normalized_question=normalized,
    )

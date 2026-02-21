from __future__ import annotations

import re
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class InputType(str, Enum):
    QUESTION = "QUESTION"
    LOGS = "LOGS"
    KUBECTL_OUTPUT = "KUBECTL_OUTPUT"
    YAML = "YAML"
    MIXED = "MIXED"


class InputSignals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_timestamp: bool = False
    has_stacktrace: bool = False
    has_kubectl_get_describe: bool = False
    has_yaml_keys: bool = False
    has_error_tokens: bool = False


class InputClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_type: InputType = InputType.QUESTION
    signals: InputSignals = Field(default_factory=InputSignals)
    likely_kind: Optional[str] = None
    likely_namespace: Optional[str] = None
    likely_name: Optional[str] = None
    snippets: List[str] = Field(default_factory=list)


_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[tT\s]\d{2}:\d{2}:\d{2}")
_STACK_RE = re.compile(r"\b(traceback|exception:|stack trace|at [\w.$]+\(.*\))\b", re.IGNORECASE)
_KUBECTL_CMD_RE = re.compile(r"\bkubectl\s+(get|describe|logs|events)\b", re.IGNORECASE)
_KUBECTL_TABLE_RE = re.compile(r"^\s*NAME\s+READY\s+STATUS", re.IGNORECASE)
_YAML_KIND_RE = re.compile(r"^\s*kind\s*:\s*([A-Za-z0-9.]+)\s*$", re.IGNORECASE | re.MULTILINE)
_YAML_NS_RE = re.compile(r"^\s*namespace\s*:\s*([a-z0-9]([-a-z0-9]*[a-z0-9])?)\s*$", re.IGNORECASE | re.MULTILINE)
_YAML_NAME_RE = re.compile(r"^\s*name\s*:\s*([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\s*$", re.IGNORECASE | re.MULTILINE)
_RES_REF_RE = re.compile(
    r"\b(pod|deployment|service|ingress|namespace|configmap|secret|job|cronjob|daemonset|statefulset)"
    r"[/:]([a-z0-9]([-a-z0-9.]*[a-z0-9])?)\b",
    re.IGNORECASE,
)
_ERR_TOKEN_RE = re.compile(
    r"\b(error|failed|failure|crashloopbackoff|imagepullbackoff|errimagepull|oomkilled|"
    r"failedscheduling|forbidden|denied|timeout|back[- ]?off)\b",
    re.IGNORECASE,
)


def _sample_lines(text: str, max_lines: int = 5) -> List[str]:
    out: List[str] = []
    for line in str(text or "").splitlines():
        token = line.strip()
        if not token:
            continue
        out.append(token[:180])
        if len(out) >= max_lines:
            break
    return out


def _likely_kind_from_text(text: str) -> Optional[str]:
    m = _YAML_KIND_RE.search(text)
    if m:
        return m.group(1)
    m = _RES_REF_RE.search(text)
    if m:
        return m.group(1).capitalize()
    return None


def _likely_namespace(text: str) -> Optional[str]:
    m = _YAML_NS_RE.search(text)
    if m:
        return m.group(1)
    m = re.search(r"\b(?:namespace|ns)\s*[:=]?\s*([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b", text, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r"\s-n\s+([a-z0-9]([-a-z0-9]*[a-z0-9])?)\b", text, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def _likely_name(text: str) -> Optional[str]:
    m = _YAML_NAME_RE.search(text)
    if m:
        return m.group(1)
    m = _RES_REF_RE.search(text)
    if m:
        return m.group(2)
    return None


def classify_input(text: str) -> InputClassification:
    payload = str(text or "")
    lowered = payload.lower()
    lines = payload.splitlines()

    has_yaml_keys = all(token in lowered for token in ["apiversion:", "kind:", "metadata:"]) or (
        "kind:" in lowered and "metadata:" in lowered and "spec:" in lowered
    )
    has_kubectl = bool(_KUBECTL_CMD_RE.search(payload) or any(_KUBECTL_TABLE_RE.search(line) for line in lines))
    has_stack = bool(_STACK_RE.search(payload))
    has_ts = bool(_TS_RE.search(payload))
    has_error = bool(_ERR_TOKEN_RE.search(payload))

    signals = InputSignals(
        has_timestamp=has_ts,
        has_stacktrace=has_stack,
        has_kubectl_get_describe=has_kubectl,
        has_yaml_keys=has_yaml_keys,
        has_error_tokens=has_error,
    )

    yaml_score = 2 if has_yaml_keys else 0
    kubectl_score = 2 if has_kubectl else 0
    logs_score = 0
    if has_stack:
        logs_score += 2
    if has_ts:
        logs_score += 1
    if has_error:
        logs_score += 1
    if re.search(r"\bpod[/\s:][a-z0-9]", lowered):
        logs_score += 1
    if "warning" in lowered and any(token in lowered for token in ["failedscheduling", "backoff", "errimagepull"]):
        logs_score += 1
    if "events:" in lowered:
        logs_score += 1

    active = []
    if yaml_score >= 2:
        active.append(InputType.YAML)
    if kubectl_score >= 2:
        active.append(InputType.KUBECTL_OUTPUT)
    if logs_score >= 2:
        active.append(InputType.LOGS)

    if len(active) > 1:
        input_type = InputType.MIXED
    elif len(active) == 1:
        input_type = active[0]
    else:
        input_type = InputType.QUESTION

    return InputClassification(
        input_type=input_type,
        signals=signals,
        likely_kind=_likely_kind_from_text(payload),
        likely_namespace=_likely_namespace(payload),
        likely_name=_likely_name(payload),
        snippets=_sample_lines(payload),
    )

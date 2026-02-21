from __future__ import annotations

import re
import time
from typing import Dict, List, Optional

from pydantic import BaseModel


class TimeWindow(BaseModel):
    start_ts: float
    end_ts: float


class ParsedQuestion(BaseModel):
    kinds: List[str] = []
    names: List[str] = []
    namespace: Optional[str] = None
    labels: Dict[str, str] = {}
    time_window: Optional[TimeWindow] = None


KIND_ALIASES = {
    "pod": ["pod", "pods"],
    "deployment": ["deployment", "deploy"],
    "service": ["service", "svc"],
    "ingress": ["ingress"],
    "ingressclass": ["ingressclass", "ingress class", "ingress classes"],
    "configmap": ["configmap", "cm"],
    "node": ["node", "nodes"],
    "namespace": ["namespace", "ns"],
    "job": ["job"],
    "cronjob": ["cronjob", "cron job"],
    "daemonset": ["daemonset", "ds"],
    "statefulset": ["statefulset", "sts"],
}


def _detect_kinds(question: str) -> List[str]:
    q = question.lower()
    found = set()
    for kind, aliases in KIND_ALIASES.items():
        for a in aliases:
            if a in q:
                found.add(kind)
    return list(found)


def _detect_names(question: str) -> List[str]:
    tokens = re.split(r"\s+", question)
    names = []
    stopwords = {"external", "pending", "service", "ingress", "pod", "deployment", "why", "how", "many", "describe", "class", "classes", "what", "wrong", "with"}
    # match typical k8s generated pod/deploy names with hashes
    for t in tokens:
        if re.match(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", t):
            if len(t) > 3:  # avoid short words
                clean = t.strip(",.?")
                if clean.lower() not in stopwords:
                    names.append(clean)
    return names


def _detect_time_window(question: str) -> Optional[TimeWindow]:
    q = question.lower()
    now = time.time()
    patterns = [
        (r"last\s+(\d+)\s+min", 60),
        (r"last\s+(\d+)\s+minutes", 60),
        (r"last\s+(\d+)\s+hour", 3600),
        (r"last\s+(\d+)\s+hours", 3600),
        (r"past\s+(\d+)\s+min", 60),
    ]
    for pat, mult in patterns:
        m = re.search(pat, q)
        if m:
            val = int(m.group(1))
            return TimeWindow(start_ts=now - val * mult, end_ts=now)
    if "recent" in q or "today" in q:
        return TimeWindow(start_ts=now - 3600, end_ts=now)
    return None


def parse_question(question: str, catalog_namespaces: List[str]) -> ParsedQuestion:
    kinds = _detect_kinds(question)
    names = _detect_names(question)
    ns = None
    for n in catalog_namespaces:
        if n in question.split():
            ns = n
            break
    return ParsedQuestion(
        kinds=kinds,
        names=names,
        namespace=ns,
        time_window=_detect_time_window(question),
    )

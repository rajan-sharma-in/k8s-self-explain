from __future__ import annotations

import hashlib
import time
from typing import Any, Dict, Iterable, List, Optional

from .redact import object_text, redact_text, safe_metadata_map
from .schema import MemoryDoc, MemoryDocType


def _to_epoch_ms(value: Any) -> int:
    if isinstance(value, (int, float)):
        if value > 10_000_000_000:
            return int(value)
        return int(float(value) * 1000)
    return int(time.time() * 1000)


def _fingerprint(parts: List[str]) -> str:
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _doc_type_from_evidence(ev_type: str) -> MemoryDocType:
    token = str(ev_type or "").lower()
    if token == "event":
        return MemoryDocType.EVENT
    if token == "pod_logs":
        return MemoryDocType.LOG_SNIPPET
    if token in {"diff_result", "diagnosis", "diagnosis_summary"}:
        return MemoryDocType.DIAGNOSIS
    return MemoryDocType.RESOURCE_SNAPSHOT


def _subject(ev: Dict[str, Any]) -> Dict[str, Any]:
    subj = ev.get("subject")
    return subj if isinstance(subj, dict) else {}


def _tags_for(kind: Optional[str], namespace: Optional[str], ev_type: str, extra: Optional[Iterable[str]] = None) -> List[str]:
    tags: List[str] = []
    if kind:
        tags.append(f"kind={kind}")
    if namespace:
        tags.append(f"ns={namespace}")
    if ev_type:
        tags.append(f"type={ev_type}")
    for item in extra or []:
        tok = str(item).strip()
        if tok:
            tags.append(tok)
    deduped: List[str] = []
    seen = set()
    for tag in tags:
        if tag not in seen:
            seen.add(tag)
            deduped.append(tag)
    return deduped[:20]


def evidence_to_memory_docs(
    evidence_items: List[Dict[str, Any]],
    *,
    cluster_context: str,
    run_id: str,
    max_docs: int = 40,
) -> List[MemoryDoc]:
    docs: List[MemoryDoc] = []
    for ev in evidence_items[: max(max_docs, 0)]:
        ev_type = str(ev.get("type") or "evidence")
        subject = _subject(ev)
        kind = subject.get("kind")
        namespace = subject.get("namespace")
        name = subject.get("name")
        ts = _to_epoch_ms(ev.get("ts"))
        text = redact_text(str(ev.get("content") or ""))
        fp = _fingerprint([ev_type, str(kind), str(namespace), str(name), text])
        docs.append(
            MemoryDoc(
                doc_id=f"ev-{fp[:24]}",
                doc_type=_doc_type_from_evidence(ev_type),
                kind=kind,
                namespace=namespace,
                name=name,
                ts=ts,
                cluster_context=cluster_context,
                run_id=run_id,
                labels={},
                annotations={},
                owner_refs=[],
                text=text,
                fingerprint=fp,
                source=str(ev.get("source") or "k8s:evidence"),
                tags=_tags_for(kind, namespace, ev_type),
            )
        )
    return docs


def k8s_object_to_memory_doc(
    obj: Dict[str, Any],
    *,
    kind: str,
    cluster_context: str,
    run_id: str,
    source: str,
) -> Optional[MemoryDoc]:
    if not isinstance(obj, dict):
        return None
    meta = obj.get("metadata") or {}
    name = meta.get("name")
    namespace = meta.get("namespace")
    labels = safe_metadata_map(meta.get("labels") or {})
    annotations = safe_metadata_map(meta.get("annotations") or {})
    owner_refs_raw = meta.get("ownerReferences") or []
    owner_refs: List[str] = []
    for owner in owner_refs_raw:
        if isinstance(owner, dict):
            k = owner.get("kind")
            n = owner.get("name")
            if k and n:
                owner_refs.append(f"{k}/{n}")

    ts = _to_epoch_ms(time.time())
    text = object_text(obj, kind=kind)
    fp = _fingerprint([kind, str(namespace), str(name), text])
    return MemoryDoc(
        doc_id=f"obj-{fp[:24]}",
        doc_type=MemoryDocType.RESOURCE_SNAPSHOT,
        kind=kind,
        namespace=namespace,
        name=name,
        ts=ts,
        cluster_context=cluster_context,
        run_id=run_id,
        labels=labels,
        annotations=annotations,
        owner_refs=owner_refs,
        text=text,
        fingerprint=fp,
        source=source,
        tags=_tags_for(kind, namespace, "snapshot"),
    )


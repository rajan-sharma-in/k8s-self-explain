from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field
from kubernetes.client import ApiException

from .capability_model import ClusterCapabilityModel
from .errors import format_api_exception_text
from .k8s_client import K8sClient


class ResolveStatus(str, Enum):
    RESOLVED = "RESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_FOUND = "NOT_FOUND"
    ERROR = "ERROR"


class ResolveCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: Optional[str] = None
    name: str
    uid: Optional[str] = None


class ResolveResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ResolveStatus
    kind: str
    name: str
    namespace: Optional[str] = None
    uid: Optional[str] = None
    candidates: List[ResolveCandidate] = Field(default_factory=list)
    message: str = ""


def _meta(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        meta = obj.get("metadata") or {}
        return {
            "name": meta.get("name"),
            "namespace": meta.get("namespace"),
            "uid": meta.get("uid"),
        }
    meta = getattr(obj, "metadata", None)
    return {
        "name": getattr(meta, "name", None),
        "namespace": getattr(meta, "namespace", None),
        "uid": getattr(meta, "uid", None),
    }


def resolve(
    *,
    k8s: K8sClient,
    capability_model: ClusterCapabilityModel,
    kind_ref: str,
    name: str,
    namespace: Optional[str] = None,
    search_limit: int = 500,
) -> ResolveResult:
    canonical = capability_model.resolve_kind_aliases(kind_ref) or kind_ref
    resource = capability_model.resource_for_kind(canonical)
    crd = capability_model.crd_for_kind(canonical)
    namespaced = bool(resource.namespaced) if resource else bool(crd and crd.scope.lower() == "namespaced")

    if not namespaced:
        try:
            obj = k8s.get_any(canonical, name=name, namespace=None)
            m = _meta(obj)
            return ResolveResult(
                status=ResolveStatus.RESOLVED,
                kind=canonical,
                name=m.get("name") or name,
                namespace=None,
                uid=m.get("uid"),
                message=f"Resolved cluster-scoped {canonical}/{name}",
            )
        except ApiException as exc:
            if getattr(exc, "status", None) == 404:
                return ResolveResult(
                    status=ResolveStatus.NOT_FOUND,
                    kind=canonical,
                    name=name,
                    message=f"{canonical}/{name} not found",
                )
            return ResolveResult(
                status=ResolveStatus.ERROR,
                kind=canonical,
                name=name,
                message=format_api_exception_text(exc, kind=canonical, name=name, namespace=None),
            )

    # namespaced path
    if namespace:
        try:
            obj = k8s.get_any(canonical, name=name, namespace=namespace)
            m = _meta(obj)
            return ResolveResult(
                status=ResolveStatus.RESOLVED,
                kind=canonical,
                name=m.get("name") or name,
                namespace=m.get("namespace") or namespace,
                uid=m.get("uid"),
                message=f"Resolved {canonical}/{name} in namespace {namespace}",
            )
        except ApiException as exc:
            if getattr(exc, "status", None) == 404:
                return ResolveResult(
                    status=ResolveStatus.NOT_FOUND,
                    kind=canonical,
                    name=name,
                    namespace=namespace,
                    message=f"{canonical}/{name} not found in namespace {namespace}",
                )
            return ResolveResult(
                status=ResolveStatus.ERROR,
                kind=canonical,
                name=name,
                namespace=namespace,
                message=format_api_exception_text(exc, kind=canonical, name=name, namespace=namespace),
            )

    # cross-namespace resolution
    matches: List[ResolveCandidate] = []
    try:
        # Fast path: server-side field selector when supported.
        items = k8s.list_any(
            canonical,
            namespace="*",
            field_selector=f"metadata.name={name}",
            limit=search_limit,
        )
    except ApiException as exc:
        if getattr(exc, "status", None) == 403:
            return ResolveResult(
                status=ResolveStatus.ERROR,
                kind=canonical,
                name=name,
                message=format_api_exception_text(exc, kind=canonical, name=name, namespace="*"),
            )
        # Fallback path when field selector isn't supported by the API server.
        items = k8s.list_any(canonical, namespace="*", limit=search_limit)

    for obj in items:
        m = _meta(obj)
        if m.get("name") == name:
            matches.append(
                ResolveCandidate(
                    namespace=m.get("namespace"),
                    name=m.get("name") or name,
                    uid=m.get("uid"),
                )
            )

    if len(matches) == 1:
        only = matches[0]
        return ResolveResult(
            status=ResolveStatus.RESOLVED,
            kind=canonical,
            name=only.name,
            namespace=only.namespace,
            uid=only.uid,
            candidates=matches,
            message=f"Resolved {canonical}/{name} to namespace {only.namespace}",
        )
    if len(matches) > 1:
        return ResolveResult(
            status=ResolveStatus.AMBIGUOUS,
            kind=canonical,
            name=name,
            candidates=matches,
            message=f"{canonical}/{name} is ambiguous across namespaces",
        )
    return ResolveResult(
        status=ResolveStatus.NOT_FOUND,
        kind=canonical,
        name=name,
        message=f"{canonical}/{name} not found across namespaces",
    )

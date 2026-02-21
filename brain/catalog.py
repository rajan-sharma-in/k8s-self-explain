from __future__ import annotations

import time
from typing import Dict, List, Optional
from dataclasses import dataclass, field

from pydantic import BaseModel

from .k8s_client import K8sClient


@dataclass
class ResourceRef:
    kind: str
    name: str
    namespace: Optional[str]
    labels: Dict[str, str]
    uid: str
    api_version: str


class CatalogSnapshot(BaseModel):
    namespaces: List[str]
    counts_by_kind: Dict[str, int]
    ingressclasses: List[str]
    loadbalancer_services: List[Dict[str, str]]
    timestamp: float
    cluster_context: str


class ClusterCatalog:
    """
    Minimal in-memory catalog refreshed from the cluster.
    """

    def __init__(self):
        self._by_kind: Dict[str, List[ResourceRef]] = {}
        self._namespaces: List[str] = []
        self._snapshot_ts: float = 0.0
        self._context: str = "unknown"

    def refresh(self, k8s: K8sClient, scope="*"):
        self._context = k8s.context.name
        self._namespaces = [ns.metadata.name for ns in k8s.list_namespaces()]
        self._by_kind = {}
        kinds = [
            "Pod",
            "Deployment",
            "Service",
            "ConfigMap",
            "Event",
            "Ingress",
            "IngressClass",
            "StorageClass",
            "Node",
            "DaemonSet",
            "StatefulSet",
            "Job",
            "CronJob",
        ]
        for kind in kinds:
            try:
                items = k8s.list_kind(kind, namespace=None if scope in ("*", None) else scope)
            except Exception:
                items = []
            refs: List[ResourceRef] = []
            for obj in items:
                meta = obj.metadata
                refs.append(
                    ResourceRef(
                        kind=kind,
                        name=meta.name,
                        namespace=getattr(meta, "namespace", None),
                        labels=meta.labels or {},
                        uid=meta.uid,
                        api_version=getattr(obj, "api_version", getattr(obj, "apiVersion", "")),
                    )
                )
            self._by_kind[kind.lower()] = refs
        self._snapshot_ts = time.time()

    def snapshot_summary(self) -> CatalogSnapshot:
        counts = {k: len(v) for k, v in self._by_kind.items()}
        lb_svcs = []
        for ref in self._by_kind.get("service", []):
            lb_svcs.append({"namespace": ref.namespace, "name": ref.name})
        ingressclasses = [r.name for r in self._by_kind.get("ingressclass", [])]
        return CatalogSnapshot(
            namespaces=self._namespaces,
            counts_by_kind=counts,
            ingressclasses=ingressclasses,
            loadbalancer_services=lb_svcs,
            timestamp=self._snapshot_ts,
            cluster_context=self._context,
        )

    def find(self, kind: str, name: str, namespace: Optional[str]) -> List[ResourceRef]:
        refs = self._by_kind.get(kind.lower(), [])
        out = []
        for r in refs:
            if r.name == name and (namespace is None or r.namespace == namespace):
                out.append(r)
        return out

    def suggest(self, kind: str, partial_name: str) -> List[ResourceRef]:
        refs = self._by_kind.get(kind.lower(), [])
        partial = partial_name.lower()
        return [r for r in refs if partial in r.name.lower()]

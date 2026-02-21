from __future__ import annotations

import time
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, ConfigDict

from .k8s_client import K8sClient


class ApiResourceCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: str
    version: str
    kind: str
    plural: str
    namespaced: bool
    verbs: List[str] = Field(default_factory=list)

    @property
    def group_version(self) -> str:
        return f"{self.group}/{self.version}" if self.group else self.version


class CrdCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: str
    kind: str
    plural: str
    scope: str
    versions: List[str] = Field(default_factory=list)

    @property
    def preferred_version(self) -> str:
        return self.versions[0] if self.versions else "v1"


_STATIC_KIND_HINTS: Dict[str, List[str]] = {
    "Pod": ["pod", "pods", "po"],
    "Deployment": ["deployment", "deployments", "deploy", "dep"],
    "Service": ["service", "services", "svc", "svcs"],
    "Ingress": ["ingress", "ingresses"],
    "IngressClass": ["ingressclass", "ingressclasses", "ingress class", "ingress classes"],
    "ConfigMap": ["configmap", "configmaps", "cm", "cms"],
    "DaemonSet": ["daemonset", "daemonsets", "ds"],
    "StatefulSet": ["statefulset", "statefulsets", "sts"],
    "Job": ["job", "jobs"],
    "CronJob": ["cronjob", "cronjobs", "cron job", "cron jobs"],
    "Namespace": ["namespace", "namespaces", "ns"],
    "Node": ["node", "nodes"],
    "PersistentVolumeClaim": ["persistentvolumeclaim", "pvc", "pvcs"],
    "PersistentVolume": ["persistentvolume", "pv", "pvs"],
}


def _singularize(word: str) -> str:
    w = word.strip().lower()
    if w.endswith("ies"):
        return f"{w[:-3]}y"
    if w.endswith("sses"):
        return w[:-2]
    if w.endswith("s") and len(w) > 3:
        return w[:-1]
    return w


class ClusterCapabilityModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster_context: str
    discovered_at: float
    api_resources: List[ApiResourceCapability] = Field(default_factory=list)
    crds: List[CrdCapability] = Field(default_factory=list)
    kind_aliases: Dict[str, str] = Field(default_factory=dict)
    kind_to_resource: Dict[str, ApiResourceCapability] = Field(default_factory=dict)
    kind_to_crd: Dict[str, CrdCapability] = Field(default_factory=dict)

    @classmethod
    def from_k8s(cls, k8s: K8sClient) -> "ClusterCapabilityModel":
        resources = [
            ApiResourceCapability(**raw)
            for raw in (k8s.discover_api_resources() or [])
            if raw.get("kind") and raw.get("plural")
        ]
        crds = [CrdCapability(**raw) for raw in (k8s.list_crds() or []) if raw.get("kind") and raw.get("plural")]

        kind_to_resource: Dict[str, ApiResourceCapability] = {}
        for res in resources:
            # Prefer resources with list/get verbs when multiple versions exist.
            key = res.kind.lower()
            current = kind_to_resource.get(key)
            if current is None:
                kind_to_resource[key] = res
                continue
            current_score = int("list" in current.verbs) + int("get" in current.verbs)
            new_score = int("list" in res.verbs) + int("get" in res.verbs)
            if new_score > current_score:
                kind_to_resource[key] = res

        kind_to_crd = {crd.kind.lower(): crd for crd in crds}
        aliases = cls._build_aliases(resources=resources, crds=crds)

        return cls(
            cluster_context=k8s.context.name,
            discovered_at=time.time(),
            api_resources=resources,
            crds=crds,
            kind_aliases=aliases,
            kind_to_resource=kind_to_resource,
            kind_to_crd=kind_to_crd,
        )

    @staticmethod
    def _build_aliases(
        resources: List[ApiResourceCapability],
        crds: List[CrdCapability],
    ) -> Dict[str, str]:
        aliases: Dict[str, str] = {}

        def add_alias(alias: str, canonical: str):
            token = alias.strip().lower()
            if token:
                aliases[token] = canonical

        for res in resources:
            canonical = res.kind
            add_alias(canonical, canonical)
            add_alias(canonical.lower(), canonical)
            add_alias(res.plural, canonical)
            add_alias(_singularize(res.plural), canonical)
            add_alias(f"{res.kind.lower()}.{res.group}" if res.group else res.kind.lower(), canonical)

        for crd in crds:
            canonical = crd.kind
            add_alias(canonical, canonical)
            add_alias(canonical.lower(), canonical)
            add_alias(crd.plural, canonical)
            add_alias(_singularize(crd.plural), canonical)
            add_alias(f"{crd.kind.lower()}.{crd.group}", canonical)

        for canonical, hint_aliases in _STATIC_KIND_HINTS.items():
            for alias in hint_aliases:
                if alias not in aliases:
                    aliases[alias] = canonical

        return aliases

    def list_api_resources(self) -> List[Dict[str, object]]:
        rows = [
            {
                "group": r.group,
                "version": r.version,
                "kind": r.kind,
                "plural": r.plural,
                "namespaced": r.namespaced,
                "verbs": r.verbs,
            }
            for r in self.api_resources
        ]
        return sorted(rows, key=lambda r: (str(r["group"]), str(r["version"]), str(r["kind"])))

    def list_crd_mappings(self) -> List[Dict[str, object]]:
        rows = [
            {
                "group": c.group,
                "kind": c.kind,
                "plural": c.plural,
                "scope": c.scope,
                "versions": c.versions,
            }
            for c in self.crds
        ]
        return sorted(rows, key=lambda r: (str(r["group"]), str(r["kind"])))

    def resolve_kind_aliases(self, user_word: str) -> Optional[str]:
        if not user_word:
            return None
        token = user_word.strip().lower()
        if token in self.kind_aliases:
            canonical = self.kind_aliases[token]
            # Return capability-backed kind when possible.
            if canonical.lower() in self.kind_to_resource:
                return self.kind_to_resource[canonical.lower()].kind
            if canonical.lower() in self.kind_to_crd:
                return self.kind_to_crd[canonical.lower()].kind
            return canonical
        return None

    def is_kind_supported(self, kind: str) -> bool:
        resolved = self.resolve_kind_aliases(kind) or kind
        return resolved.lower() in self.kind_to_resource or resolved.lower() in self.kind_to_crd

    def resource_for_kind(self, kind: str) -> Optional[ApiResourceCapability]:
        resolved = self.resolve_kind_aliases(kind) or kind
        return self.kind_to_resource.get(resolved.lower())

    def crd_for_kind(self, kind: str) -> Optional[CrdCapability]:
        resolved = self.resolve_kind_aliases(kind) or kind
        return self.kind_to_crd.get(resolved.lower())

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from kubernetes import client, config
from kubernetes.client import ApiException


def _load_config():
    try:
        config.load_incluster_config()
        return "incluster"
    except config.ConfigException:
        active = None
        if hasattr(config, "list_kube_config_contexts"):
            try:
                _, active = config.list_kube_config_contexts()
            except Exception:
                active = None
        try:
            config.load_kube_config(context=active["name"] if active else None)
        except TypeError:
            # Some test stubs only accept zero-arg load_kube_config.
            config.load_kube_config()
        return active["name"] if active else "default"


@dataclass
class ClusterContext:
    name: str


class K8sClient:
    """
    Thin wrapper around the official kubernetes client with a stable surface
    that the tools registry can depend on. All methods raise ApiException on
    failure so callers can capture gaps cleanly.
    """

    def __init__(self):
        ctx_name = _load_config()
        self.context = ClusterContext(name=ctx_name)
        self.api_client = getattr(client, "ApiClient", lambda: None)()
        self.core = getattr(client, "CoreV1Api", lambda: None)()
        self.apps = getattr(client, "AppsV1Api", lambda: None)()
        self.net = getattr(client, "NetworkingV1Api", lambda: None)()
        self.batch = getattr(client, "BatchV1Api", lambda: None)()
        self.storage = getattr(client, "StorageV1Api", lambda: None)()
        self.apiext = getattr(client, "ApiextensionsV1Api", lambda: None)()
        self.custom = getattr(client, "CustomObjectsApi", lambda: None)()

    # ---------- basic listers ----------
    def list_namespaces(self):
        return self.core.list_namespace().items

    def list_kind(self, kind: str, namespace: Optional[str] = None):
        """
        Minimal dynamic dispatch for common kinds we support.
        """
        kind_lower = kind.lower()
        if kind_lower == "pod":
            return (self.core.list_pod_for_all_namespaces() if namespace in (None, "*") else self.core.list_namespaced_pod(namespace=namespace)).items
        if kind_lower == "deployment":
            return (self.apps.list_deployment_for_all_namespaces() if namespace in (None, "*") else self.apps.list_namespaced_deployment(namespace=namespace)).items
        if kind_lower == "service":
            return (self.core.list_service_for_all_namespaces() if namespace in (None, "*") else self.core.list_namespaced_service(namespace=namespace)).items
        if kind_lower == "configmap":
            return (self.core.list_config_map_for_all_namespaces() if namespace in (None, "*") else self.core.list_namespaced_config_map(namespace=namespace)).items
        if kind_lower == "event":
            return (self.core.list_event_for_all_namespaces() if namespace in (None, "*") else self.core.list_namespaced_event(namespace=namespace)).items
        if kind_lower == "namespace":
            return self.core.list_namespace().items
        if kind_lower == "ingress":
            return (self.net.list_ingress_for_all_namespaces() if namespace in (None, "*") else self.net.list_namespaced_ingress(namespace=namespace)).items
        if kind_lower == "node":
            return self.core.list_node().items
        if kind_lower == "daemonset":
            return (self.apps.list_daemon_set_for_all_namespaces() if namespace in (None, "*") else self.apps.list_namespaced_daemon_set(namespace=namespace)).items
        if kind_lower == "statefulset":
            return (self.apps.list_stateful_set_for_all_namespaces() if namespace in (None, "*") else self.apps.list_namespaced_stateful_set(namespace=namespace)).items
        if kind_lower == "job":
            return (self.batch.list_job_for_all_namespaces() if namespace in (None, "*") else self.batch.list_namespaced_job(namespace=namespace)).items
        if kind_lower == "cronjob":
            return (self.batch.list_cron_job_for_all_namespaces() if namespace in (None, "*") else self.batch.list_namespaced_cron_job(namespace=namespace)).items
        if kind_lower == "ingressclass":
            return self.net.list_ingress_class().items
        if kind_lower == "storageclass" and self.storage:
            return self.storage.list_storage_class().items
        raise ValueError(f"Unsupported kind: {kind}")

    def get_object(self, kind: str, name: str, namespace: Optional[str] = None):
        kind_lower = kind.lower()
        try:
            if kind_lower == "pod":
                return self.core.read_namespaced_pod(name=name, namespace=namespace)
            if kind_lower == "deployment":
                return self.apps.read_namespaced_deployment(name=name, namespace=namespace)
            if kind_lower == "service":
                return self.core.read_namespaced_service(name=name, namespace=namespace)
            if kind_lower == "ingress":
                return self.net.read_namespaced_ingress(name=name, namespace=namespace)
            if kind_lower == "namespace":
                return self.core.read_namespace(name=name)
            if kind_lower == "configmap":
                return self.core.read_namespaced_config_map(name=name, namespace=namespace)
            if kind_lower == "daemonset":
                return self.apps.read_namespaced_daemon_set(name=name, namespace=namespace)
            if kind_lower == "statefulset":
                return self.apps.read_namespaced_stateful_set(name=name, namespace=namespace)
            if kind_lower == "job":
                return self.batch.read_namespaced_job(name=name, namespace=namespace)
            if kind_lower == "cronjob":
                return self.batch.read_namespaced_cron_job(name=name, namespace=namespace)
            if kind_lower == "ingressclass":
                return self.net.read_ingress_class(name=name)
            if kind_lower == "storageclass" and self.storage:
                return self.storage.read_storage_class(name=name)
            if kind_lower == "node":
                return self.core.read_node(name=name)
        except ApiException:
            raise
        raise ValueError(f"Unsupported kind: {kind}")

    # ---------- discovery ----------
    def _call_api_json(
        self,
        path: str,
        *,
        query_params: Optional[List[tuple[str, str]]] = None,
        ignore_errors: bool = True,
    ) -> Optional[Dict[str, Any]]:
        if self.api_client is None:
            return None

        call_kwargs = [
            {"_preload_content": False, "_return_http_data_only": True},
            {"_preload_content": False},
            {"_return_http_data_only": True},
            {},
        ]
        for kwargs in call_kwargs:
            try:
                resp = self.api_client.call_api(
                    path,
                    "GET",
                    auth_settings=["BearerToken"],
                    response_type="object",
                    query_params=query_params,
                    **kwargs,
                )
            except TypeError:
                continue
            except Exception:
                if ignore_errors:
                    return None
                raise

            data = resp[0] if isinstance(resp, tuple) else resp
            if hasattr(data, "data"):
                data = data.data
            if hasattr(data, "to_dict"):
                data = data.to_dict()
            if isinstance(data, (bytes, bytearray)):
                try:
                    data = json.loads(data.decode("utf-8"))
                except Exception:
                    return None
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except Exception:
                    return None
            if isinstance(data, dict):
                return data
        return None

    def _resolve_kind_ref(self, kind_ref: str) -> Dict[str, Any]:
        """
        Resolve kind references from:
        - Kind (e.g. Pod)
        - plural (e.g. pods)
        - explicit group/version/resource (e.g. apps/v1/deployments)
        - explicit core version/resource (e.g. v1/pods)
        """
        ref = (kind_ref or "").strip()
        if not ref:
            raise ValueError("kind_ref is required")

        resources = self.discover_api_resources()
        if not resources:
            raise ValueError("API discovery unavailable")

        parts = [p for p in ref.split("/") if p]
        if len(parts) == 3:
            group, version, plural = parts
            for row in resources:
                if row.get("group") == group and row.get("version") == version and row.get("plural") == plural:
                    return row
        elif len(parts) == 2:
            version, plural = parts
            for row in resources:
                if row.get("group") in ("", None) and row.get("version") == version and row.get("plural") == plural:
                    return row

        token = ref.lower()
        for row in resources:
            kind = str(row.get("kind", "")).lower()
            plural = str(row.get("plural", "")).lower()
            if token in {kind, plural}:
                return row
            if token.endswith("s") and token[:-1] == kind:
                return row
            if plural.endswith("s") and token == plural[:-1]:
                return row

        raise ValueError(f"Unsupported kind reference: {kind_ref}")

    def list_any(
        self,
        kind_ref: str,
        namespace: Optional[str] = "*",
        label_selector: Optional[str] = None,
        field_selector: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[Any]:
        meta = self._resolve_kind_ref(kind_ref)
        group = meta.get("group") or ""
        version = meta.get("version") or "v1"
        plural = meta.get("plural")
        namespaced = bool(meta.get("namespaced", False))

        query: List[tuple[str, str]] = []
        if label_selector:
            query.append(("labelSelector", label_selector))
        if field_selector:
            query.append(("fieldSelector", field_selector))
        if limit is not None:
            query.append(("limit", str(limit)))

        if group:
            base = f"/apis/{group}/{version}"
        else:
            base = f"/api/{version}"

        ns = None if namespace in (None, "*") else namespace
        if namespaced and ns:
            path = f"{base}/namespaces/{ns}/{plural}"
        else:
            path = f"{base}/{plural}"

        doc = self._call_api_json(path, query_params=query, ignore_errors=False) or {}
        items = doc.get("items")
        if isinstance(items, list):
            return items
        return []

    def get_any(
        self,
        kind_ref: str,
        name: str,
        namespace: Optional[str] = None,
    ) -> Dict[str, Any]:
        meta = self._resolve_kind_ref(kind_ref)
        group = meta.get("group") or ""
        version = meta.get("version") or "v1"
        plural = meta.get("plural")
        namespaced = bool(meta.get("namespaced", False))

        if namespaced and not namespace:
            raise ValueError(f"{kind_ref} is namespaced; namespace is required for get")

        if group:
            base = f"/apis/{group}/{version}"
        else:
            base = f"/api/{version}"
        if namespaced:
            path = f"{base}/namespaces/{namespace}/{plural}/{name}"
        else:
            path = f"{base}/{plural}/{name}"

        doc = self._call_api_json(path, ignore_errors=False) or {}
        if not doc:
            raise ValueError(f"Object not found or empty response for {kind_ref}/{name}")
        return doc

    def discover_api_resources(self) -> List[Dict[str, Any]]:
        """
        Return discovered resources across core and named API groups.
        Each item contains: group, version, kind, plural, namespaced, verbs.
        """
        resources: List[Dict[str, Any]] = []
        seen: set[tuple[str, str, str, str]] = set()

        # Core versions.
        core_index = self._call_api_json("/api") or {"versions": ["v1"]}
        for version in core_index.get("versions", ["v1"]):
            doc = self._call_api_json(f"/api/{version}") or {}
            for res in doc.get("resources", []):
                name = (res.get("name") or "").strip()
                kind = (res.get("kind") or "").strip()
                if not name or not kind or "/" in name:
                    continue
                key = ("", version, kind.lower(), name.lower())
                if key in seen:
                    continue
                seen.add(key)
                resources.append(
                    {
                        "group": "",
                        "version": version,
                        "kind": kind,
                        "plural": name,
                        "namespaced": bool(res.get("namespaced", False)),
                        "verbs": sorted(set(res.get("verbs") or [])),
                    }
                )

        # Named API groups.
        api_groups = self._call_api_json("/apis") or {}
        for group_doc in api_groups.get("groups", []):
            versions = []
            preferred = ((group_doc.get("preferredVersion") or {}).get("groupVersion") or "").strip()
            if preferred:
                versions.append(preferred)
            for ver in group_doc.get("versions", []):
                gv = (ver.get("groupVersion") or "").strip()
                if gv and gv not in versions:
                    versions.append(gv)

            for gv in versions:
                gv_doc = self._call_api_json(f"/apis/{gv}") or {}
                if "/" in gv:
                    group, version = gv.split("/", 1)
                else:
                    group, version = gv, ""
                for res in gv_doc.get("resources", []):
                    name = (res.get("name") or "").strip()
                    kind = (res.get("kind") or "").strip()
                    if not name or not kind or "/" in name:
                        continue
                    key = (group, version, kind.lower(), name.lower())
                    if key in seen:
                        continue
                    seen.add(key)
                    resources.append(
                        {
                            "group": group,
                            "version": version,
                            "kind": kind,
                            "plural": name,
                            "namespaced": bool(res.get("namespaced", False)),
                            "verbs": sorted(set(res.get("verbs") or [])),
                        }
                    )

        return resources

    def list_crds(self) -> List[Dict[str, Any]]:
        """
        Return CRD metadata with kind/plural/group and served versions.
        """
        if not self.apiext:
            return []
        try:
            items = self.apiext.list_custom_resource_definition().items
        except Exception:
            return []

        out: List[Dict[str, Any]] = []
        for crd in items:
            spec = crd.spec
            served_versions = [v.name for v in (spec.versions or []) if getattr(v, "served", False)]
            out.append(
                {
                    "group": spec.group,
                    "kind": spec.names.kind,
                    "plural": spec.names.plural,
                    "scope": spec.scope,
                    "versions": served_versions,
                }
            )
        return out

    # ---------- custom resources ----------
    def list_custom_resource(
        self,
        group: str,
        version: str,
        plural: str,
        namespace: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if not self.custom:
            raise ValueError("CustomObjectsApi is not available")
        if namespace in (None, "*"):
            result = self.custom.list_cluster_custom_object(group=group, version=version, plural=plural)
        else:
            result = self.custom.list_namespaced_custom_object(
                group=group,
                version=version,
                namespace=namespace,
                plural=plural,
            )
        return list(result.get("items") or [])

    def get_custom_resource(
        self,
        group: str,
        version: str,
        plural: str,
        name: str,
        namespace: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.custom:
            raise ValueError("CustomObjectsApi is not available")
        if namespace in (None, "*"):
            return self.custom.get_cluster_custom_object(group=group, version=version, plural=plural, name=name)
        return self.custom.get_namespaced_custom_object(
            group=group,
            version=version,
            namespace=namespace,
            plural=plural,
            name=name,
        )

    def get_events_for_uid(self, uid: str, namespace: Optional[str] = None, limit: int = 20):
        field_sel = f"involvedObject.uid={uid}"
        events = self.core.list_namespaced_event(namespace=namespace, field_selector=field_sel).items if namespace else self.core.list_event_for_all_namespaces(field_selector=field_sel).items
        return sorted(events, key=lambda e: e.last_timestamp or e.event_time or e.metadata.creation_timestamp)[-limit:]

    def get_pod_logs_tail(self, namespace: str, pod: str, container: Optional[str] = None, lines: int = 80):
        return self.core.read_namespaced_pod_log(name=pod, namespace=namespace, tail_lines=lines, container=container)

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from typing import List

from kubernetes.client import ApiException

from ..config import settings
from .embedding import hash_embed
from .kube import get_clients
from .qdrant_store import ensure_collection, get_client, upsert_documents
from .state import StateStore


def _now():
    return datetime.now(timezone.utc).isoformat()


def _build_doc(kind: str, name: str, namespace: str | None, text: str, tags: List[str]) -> dict:
    ns_for_id = namespace or "cluster"
    doc = {
        "doc_id": f"{ns_for_id.lower()}/{kind.lower()}/{name}",
        "kind": kind,
        "namespace": namespace or "<cluster>",
        "name": name,
        "ts": _now(),
        "text": text.strip(),
        "tags": tags,
    }
    doc["vector"] = hash_embed(doc["text"])
    return doc


def _list_ns_or_all(list_ns_fn, list_all_fn, namespace: str | None, **kwargs):
    if namespace is None:
        return list_all_fn(**kwargs).items
    return list_ns_fn(namespace=namespace, **kwargs).items


def _pod_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    pods = _list_ns_or_all(
        core_api.list_namespaced_pod,
        core_api.list_pod_for_all_namespaces,
        settings.namespace,
    )
    for pod in pods:
        name = pod.metadata.name
        namespace = pod.metadata.namespace
        status = pod.status
        restarts = sum((cs.restart_count or 0) for cs in (status.container_statuses or []))
        reasons = [
            cs.state.waiting.reason
            for cs in (status.container_statuses or [])
            if cs.state and cs.state.waiting and cs.state.waiting.reason
        ]
        tags = ["pod"]
        if "CrashLoopBackOff" in reasons:
            tags.append("crashloop")
        text = (
            f"Pod {name} phase={status.phase} host={status.host_ip} pod_ip={status.pod_ip} "
            f"restarts={restarts} conditions="
            f"{[(c.type, c.status) for c in (status.conditions or [])]} "
            f"images={[cs.image for cs in (status.container_statuses or [])]} "
            f"reasons={reasons}"
        )
        docs.append(_build_doc("Pod", name, namespace, text, tags))

        if "CrashLoopBackOff" in reasons:
            for cs in status.container_statuses or []:
                if not cs.state or not cs.state.waiting or cs.state.waiting.reason != "CrashLoopBackOff":
                    continue
                try:
                    log = core_api.read_namespaced_pod_log(
                        name=name,
                        namespace=namespace,
                        tail_lines=80,
                    )
                except ApiException as exc:  # pragma: no cover - best effort
                    log = f"could not read logs: {exc}"
                log_text = f"Logs for {name} ({cs.name}) tail=80\n{log}"
                docs.append(
                    _build_doc(
                        "PodLog",
                        f"{name}-{cs.name}",
                        namespace,
                        log_text,
                        ["log", "crashloop"],
                    )
                )
    return docs


def _deploy_docs(apps_api) -> List[dict]:
    docs: List[dict] = []
    deps = _list_ns_or_all(
        apps_api.list_namespaced_deployment,
        apps_api.list_deployment_for_all_namespaces,
        settings.namespace,
    )
    for dep in deps:
        name = dep.metadata.name
        namespace = dep.metadata.namespace
        st = dep.status
        text = (
            f"Deployment {name} desired={dep.spec.replicas} ready={st.ready_replicas} "
            f"updated={st.updated_replicas} available={st.available_replicas}"
        )
        docs.append(_build_doc("Deployment", name, namespace, text, ["deployment"]))
    return docs


def _daemonset_docs(apps_api) -> List[dict]:
    docs: List[dict] = []
    dsets = _list_ns_or_all(
        apps_api.list_namespaced_daemon_set,
        apps_api.list_daemon_set_for_all_namespaces,
        settings.namespace,
    )
    for ds in dsets:
        name = ds.metadata.name
        namespace = ds.metadata.namespace
        st = ds.status
        text = (
            f"DaemonSet {name} desired={st.desired_number_scheduled} current={st.current_number_scheduled} "
            f"ready={st.number_ready} available={st.number_available}"
        )
        docs.append(_build_doc("DaemonSet", name, namespace, text, ["daemonset"]))
    return docs


def _statefulset_docs(apps_api) -> List[dict]:
    docs: List[dict] = []
    ssets = _list_ns_or_all(
        apps_api.list_namespaced_stateful_set,
        apps_api.list_stateful_set_for_all_namespaces,
        settings.namespace,
    )
    for ss in ssets:
        name = ss.metadata.name
        namespace = ss.metadata.namespace
        st = ss.status
        text = f"StatefulSet {name} ready={st.ready_replicas} current={st.current_replicas}"
        docs.append(_build_doc("StatefulSet", name, namespace, text, ["statefulset"]))
    return docs


def _job_docs(batch_api) -> List[dict]:
    docs: List[dict] = []
    jobs = _list_ns_or_all(
        batch_api.list_namespaced_job,
        batch_api.list_job_for_all_namespaces,
        settings.namespace,
    )
    for job in jobs:
        name = job.metadata.name
        namespace = job.metadata.namespace
        st = job.status
        text = (
            f"Job {name} succeeded={st.succeeded} active={st.active} failed={st.failed} "
            f"conditions={[(c.type, c.status) for c in (st.conditions or [])]}"
        )
        docs.append(_build_doc("Job", name, namespace, text, ["job"]))
    return docs


def _cronjob_docs(batch_api) -> List[dict]:
    docs: List[dict] = []
    cjs = _list_ns_or_all(
        batch_api.list_namespaced_cron_job,
        batch_api.list_cron_job_for_all_namespaces,
        settings.namespace,
    )
    for cj in cjs:
        name = cj.metadata.name
        namespace = cj.metadata.namespace
        text = (
            f"CronJob {name} schedule={cj.spec.schedule} suspend={cj.spec.suspend} "
            f"active={[a.name for a in (cj.status.active or [])]}"
        )
        docs.append(_build_doc("CronJob", name, namespace, text, ["cronjob"]))
    return docs


def _service_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    svcs = _list_ns_or_all(
        core_api.list_namespaced_service,
        core_api.list_service_for_all_namespaces,
        settings.namespace,
    )
    for svc in svcs:
        name = svc.metadata.name
        namespace = svc.metadata.namespace
        ports = [f"{p.port}->{p.target_port}" for p in svc.spec.ports]
        text = (
            f"Service {name} type={svc.spec.type} selector={svc.spec.selector} ports={ports}"
        )
        docs.append(_build_doc("Service", name, namespace, text, ["service"]))
    return docs


def _ingress_docs(net_api) -> List[dict]:
    docs: List[dict] = []
    ing_list = _list_ns_or_all(
        net_api.list_namespaced_ingress,
        net_api.list_ingress_for_all_namespaces,
        settings.namespace,
    )
    for ing in ing_list:
        name = ing.metadata.name
        namespace = ing.metadata.namespace
        rules = []
        for rule in ing.spec.rules or []:
            host = rule.host or "*"
            for path in rule.http.paths:
                rules.append(f"{host}{path.path}->{path.backend.service.name}:{path.backend.service.port.number}")
        text = f"Ingress {name} rules={rules}"
        docs.append(_build_doc("Ingress", name, namespace, text, ["ingress"]))
    return docs


def _configmap_docs(core_api, state: StateStore) -> List[dict]:
    docs: List[dict] = []
    cms = _list_ns_or_all(
        core_api.list_namespaced_config_map,
        core_api.list_config_map_for_all_namespaces,
        settings.namespace,
    )
    for cm in cms:
        name = cm.metadata.name
        namespace = cm.metadata.namespace
        data = cm.data or {}
        payload = json.dumps(data, sort_keys=True)
        text = f"ConfigMap {name} data={payload}"
        docs.append(_build_doc("ConfigMap", name, namespace, text, ["configmap"]))

        current_hash = StateStore.hash_configmap(cm)
        prev = state.get_previous(namespace, name)
        if prev and prev.get("hash") != current_hash:
            changes = []
            old_data = prev.get("data", {})
            keys = set(old_data.keys()) | set(data.keys())
            for k in keys:
                old_val = old_data.get(k, "<missing>")
                new_val = data.get(k, "<missing>")
                if old_val != new_val:
                    changes.append(f"{k}: {old_val} -> {new_val}")
            change_text = "ConfigMap change " + "; ".join(changes)
            docs.append(
                _build_doc(
                    "ConfigMapChange",
                    name,
                    namespace,
                    change_text,
                    ["configmap_change"],
                )
            )
        state.record_configmap(namespace, name, current_hash, data)
    state.save()
    return docs


def _event_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    events = _list_ns_or_all(
        core_api.list_namespaced_event,
        core_api.list_event_for_all_namespaces,
        settings.namespace,
    )
    for ev in events:
        involved = ev.involved_object
        name = ev.metadata.name
        namespace = ev.metadata.namespace or involved.namespace or settings.namespace or "<cluster>"
        text = (
            f"Event {name} reason={ev.reason} type={ev.type} message={ev.message} "
            f"involved={involved.kind}/{involved.name}"
        )
        docs.append(_build_doc("Event", name, namespace, text, ["event"]))
    return docs


def _node_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    nodes = core_api.list_node().items
    for node in nodes:
        name = node.metadata.name
        capacity = node.status.capacity or {}
        alloc = node.status.allocatable or {}
        text = (
            f"Node {name} capacity={capacity} allocatable={alloc} conditions="
            f"{[(c.type, c.status) for c in (node.status.conditions or [])]}"
        )
        docs.append(_build_doc("Node", name, None, text, ["node", "cluster"]))
    return docs


def _pv_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    pvs = core_api.list_persistent_volume().items
    for pv in pvs:
        name = pv.metadata.name
        cap = pv.spec.capacity or {}
        phase = pv.status.phase
        claim = (
            f"{pv.spec.claim_ref.namespace}/{pv.spec.claim_ref.name}"
            if pv.spec.claim_ref
            else "<unbound>"
        )
        text = f"PV {name} phase={phase} capacity={cap} claim={claim} storage_class={pv.spec.storage_class_name}"
        docs.append(_build_doc("PersistentVolume", name, None, text, ["pv", "storage"]))
    return docs


def _pvc_docs(core_api) -> List[dict]:
    docs: List[dict] = []
    pvcs = _list_ns_or_all(
        core_api.list_namespaced_persistent_volume_claim,
        core_api.list_persistent_volume_claim_for_all_namespaces,
        settings.namespace,
    )
    for pvc in pvcs:
        name = pvc.metadata.name
        namespace = pvc.metadata.namespace
        phase = pvc.status.phase
        vol = pvc.spec.volume_name or "<pending>"
        cap = pvc.status.capacity or {}
        text = f"PVC {name} phase={phase} volume={vol} capacity={cap} storage_class={pvc.spec.storage_class_name}"
        docs.append(_build_doc("PersistentVolumeClaim", name, namespace, text, ["pvc", "storage"]))
    return docs


def collect_documents(state: StateStore) -> List[dict]:
    core_api, apps_api, net_api, batch_api = get_clients()
    docs: List[dict] = []
    docs.extend(_pod_docs(core_api))
    docs.extend(_deploy_docs(apps_api))
    docs.extend(_daemonset_docs(apps_api))
    docs.extend(_statefulset_docs(apps_api))
    docs.extend(_job_docs(batch_api))
    docs.extend(_cronjob_docs(batch_api))
    docs.extend(_service_docs(core_api))
    docs.extend(_ingress_docs(net_api))
    docs.extend(_configmap_docs(core_api, state))
    docs.extend(_event_docs(core_api))
    docs.extend(_node_docs(core_api))
    docs.extend(_pv_docs(core_api))
    docs.extend(_pvc_docs(core_api))
    return docs


def ingest_once():
    client = get_client(settings.qdrant_url)
    ensure_collection(client, settings.qdrant_collection)
    state = StateStore(settings.state_file)
    docs = collect_documents(state)
    try:
        upsert_documents(client, settings.qdrant_collection, docs)
    except Exception as exc:  # pragma: no cover - defensive
        print(f"Failed to upsert into Qdrant: {exc}", flush=True)
        raise
    return len(docs)


def ingest_watch():
    while True:
        count = ingest_once()
        print(f"Ingested {count} documents", flush=True)
        time.sleep(settings.ingest_interval)


def main():
    parser = argparse.ArgumentParser(description="Brain ingestion loop")
    parser.add_argument("--watch", action="store_true", help="run continuously")
    args = parser.parse_args()
    if args.watch:
        ingest_watch()
    else:
        count = ingest_once()
        print(f"Ingested {count} documents", flush=True)


if __name__ == "__main__":
    main()

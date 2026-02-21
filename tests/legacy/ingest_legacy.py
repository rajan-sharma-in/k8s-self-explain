from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import sys
import types

# Stub kubernetes and qdrant clients to avoid real deps during unit tests.
class DummyCoreV1Api:
    def __init__(self):
        self._pods = []

    def list_pod_for_all_namespaces(self):
        return _ns(items=self._pods)

    def list_namespaced_pod(self, namespace):
        return _ns(items=[p for p in self._pods if getattr(p.metadata, "namespace", None) == namespace])


class DummyAppsV1Api:
    ...


class DummyNetworkingV1Api:
    ...


class DummyBatchV1Api:
    ...


k8s_client_stub = types.SimpleNamespace(
    ApiException=Exception,
    CoreV1Api=DummyCoreV1Api,
    AppsV1Api=DummyAppsV1Api,
    NetworkingV1Api=DummyNetworkingV1Api,
    BatchV1Api=DummyBatchV1Api,
)
k8s_config_stub = types.SimpleNamespace(
    load_incluster_config=lambda: None,
    load_kube_config=lambda: None,
    ConfigException=Exception,
)
k8s_module = types.SimpleNamespace(client=k8s_client_stub, config=k8s_config_stub)
sys.modules.setdefault("kubernetes", k8s_module)
sys.modules.setdefault("kubernetes.client", k8s_client_stub)
sys.modules.setdefault("kubernetes.config", k8s_config_stub)

class DummyQdrantClient:
    ...

qdrant_models_stub = types.SimpleNamespace(
    PointStruct=object,
    VectorParams=object,
    Distance=types.SimpleNamespace(COSINE="cosine"),
)
qdrant_stub = types.SimpleNamespace(QdrantClient=DummyQdrantClient, models=qdrant_models_stub)
sys.modules.setdefault("qdrant_client", qdrant_stub)
sys.modules.setdefault("qdrant_client.models", qdrant_models_stub)

from brain import config
from brain._legacy import ingest
from brain._legacy.state import StateStore


def _ns(**kwargs):
    return SimpleNamespace(**kwargs)


class FakeCoreApi:
    def __init__(self, pods, services, ingresses, configmaps, events, nodes, pvs, pvcs):
        self._pods = pods
        self._services = services
        self._ingresses = ingresses
        self._configmaps = configmaps
        self._events = events
        self._nodes = nodes
        self._pvs = pvs
        self._pvcs = pvcs

    def list_namespaced_pod(self, namespace):
        return _ns(items=[p for p in self._pods if p.metadata.namespace == namespace])

    def list_pod_for_all_namespaces(self):
        return _ns(items=self._pods)

    def read_namespaced_pod_log(self, name, namespace, tail_lines=80):
        return f"log-{namespace}-{name}"

    def list_namespaced_service(self, namespace):
        return _ns(items=[s for s in self._services if s.metadata.namespace == namespace])

    def list_service_for_all_namespaces(self):
        return _ns(items=self._services)

    def list_namespaced_ingress(self, namespace):
        return _ns(items=[i for i in self._ingresses if i.metadata.namespace == namespace])

    def list_ingress_for_all_namespaces(self):
        return _ns(items=self._ingresses)

    def list_namespaced_config_map(self, namespace):
        return _ns(items=[c for c in self._configmaps if c.metadata.namespace == namespace])

    def list_config_map_for_all_namespaces(self):
        return _ns(items=self._configmaps)

    def list_namespaced_event(self, namespace, field_selector=None):
        return _ns(items=[e for e in self._events if (e.metadata.namespace or "") == namespace])

    def list_event_for_all_namespaces(self):
        return _ns(items=self._events)

    def list_node(self):
        return _ns(items=self._nodes)

    def list_persistent_volume(self):
        return _ns(items=self._pvs)

    def list_namespaced_persistent_volume_claim(self, namespace):
        return _ns(items=[p for p in self._pvcs if p.metadata.namespace == namespace])

    def list_persistent_volume_claim_for_all_namespaces(self):
        return _ns(items=self._pvcs)


class FakeAppsApi:
    def __init__(self, deployments, daemonsets, statefulsets):
        self._deps = deployments
        self._ds = daemonsets
        self._ss = statefulsets

    def list_namespaced_deployment(self, namespace):
        return _ns(items=[d for d in self._deps if d.metadata.namespace == namespace])

    def list_deployment_for_all_namespaces(self):
        return _ns(items=self._deps)

    def list_namespaced_daemon_set(self, namespace):
        return _ns(items=[d for d in self._ds if d.metadata.namespace == namespace])

    def list_daemon_set_for_all_namespaces(self):
        return _ns(items=self._ds)

    def list_namespaced_stateful_set(self, namespace):
        return _ns(items=[s for s in self._ss if s.metadata.namespace == namespace])

    def list_stateful_set_for_all_namespaces(self):
        return _ns(items=self._ss)


class FakeBatchApi:
    def __init__(self, jobs, cronjobs):
        self._jobs = jobs
        self._cjs = cronjobs

    def list_namespaced_job(self, namespace):
        return _ns(items=[j for j in self._jobs if j.metadata.namespace == namespace])

    def list_job_for_all_namespaces(self):
        return _ns(items=self._jobs)

    def list_namespaced_cron_job(self, namespace):
        return _ns(items=[c for c in self._cjs if c.metadata.namespace == namespace])

    def list_cron_job_for_all_namespaces(self):
        return _ns(items=self._cjs)


class FakeNetApi:
    def __init__(self, ingresses):
        self._ing = ingresses

    def list_namespaced_ingress(self, namespace):
        return _ns(items=[i for i in self._ing if i.metadata.namespace == namespace])

    def list_ingress_for_all_namespaces(self):
        return _ns(items=self._ing)


def make_sample_objects():
    pods = [
        _ns(
            metadata=_ns(name="pod-a", namespace="ns1"),
            status=_ns(
                phase="Running",
                host_ip="10.0.0.1",
                pod_ip="10.1.0.1",
                container_statuses=[_ns(restart_count=0, state=_ns(waiting=None), image="img-a", name="c1")],
                conditions=[],
            ),
        ),
        _ns(
            metadata=_ns(name="pod-b", namespace="ns2"),
            status=_ns(
                phase="CrashLoopBackOff",
                host_ip="10.0.0.2",
                pod_ip="10.1.0.2",
                container_statuses=[
                    _ns(restart_count=3, state=_ns(waiting=_ns(reason="CrashLoopBackOff", message="backoff")), image="img-b", name="c1")
                ],
                conditions=[],
            ),
        ),
    ]
    services = [
        _ns(metadata=_ns(name="svc-a", namespace="ns1"), spec=_ns(type="ClusterIP", selector={"app": "a"}, ports=[_ns(port=80, target_port=8080)])),
    ]
    ingresses = [
        _ns(
            metadata=_ns(name="ing-a", namespace="ns1"),
            spec=_ns(rules=[_ns(host="example.com", http=_ns(paths=[_ns(path="/", backend=_ns(service=_ns(name="svc-a", port=_ns(number=80))))]))]),
        )
    ]
    configmaps = [
        _ns(metadata=_ns(name="cm-a", namespace="ns1"), data={"k": "v1"}),
        _ns(metadata=_ns(name="cm-a", namespace="ns2"), data={"k": "v2"}),
    ]
    events = [
        _ns(metadata=_ns(name="event-a", namespace="ns1"), reason="Started", type="Normal", message="Pod started", involved_object=_ns(kind="Pod", name="pod-a")),
    ]
    nodes = [
        _ns(metadata=_ns(name="node-1"), status=_ns(capacity={"cpu": "4"}, allocatable={"cpu": "4"}, conditions=[])),
    ]
    pvs = [
        _ns(metadata=_ns(name="pv-a"), spec=_ns(capacity={"storage": "1Gi"}, claim_ref=_ns(namespace="ns1", name="pvc-a"), storage_class_name="standard"), status=_ns(phase="Bound")),
    ]
    pvcs = [
        _ns(metadata=_ns(name="pvc-a", namespace="ns1"), spec=_ns(volume_name="pv-a", storage_class_name="standard"), status=_ns(phase="Bound", capacity={"storage": "1Gi"})),
    ]
    deployments = [
        _ns(metadata=_ns(name="dep-a", namespace="ns1"), spec=_ns(replicas=1), status=_ns(ready_replicas=1, updated_replicas=1, available_replicas=1)),
    ]
    daemonsets = [
        _ns(metadata=_ns(name="ds-a", namespace="ns1"), status=_ns(desired_number_scheduled=1, current_number_scheduled=1, number_ready=1, number_available=1)),
    ]
    statefulsets = [
        _ns(metadata=_ns(name="ss-a", namespace="ns2"), status=_ns(ready_replicas=1, current_replicas=1)),
    ]
    jobs = [
        _ns(metadata=_ns(name="job-a", namespace="ns1"), status=_ns(succeeded=1, active=0, failed=0, conditions=[])),
    ]
    cronjobs = [
        _ns(metadata=_ns(name="cj-a", namespace="ns2"), spec=_ns(schedule="*/5 * * * *", suspend=False), status=_ns(active=[])),
    ]
    return {
        "pods": pods,
        "services": services,
        "ingresses": ingresses,
        "configmaps": configmaps,
        "events": events,
        "nodes": nodes,
        "pvs": pvs,
        "pvcs": pvcs,
        "deployments": deployments,
        "daemonsets": daemonsets,
        "statefulsets": statefulsets,
        "jobs": jobs,
        "cronjobs": cronjobs,
    }


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.old_ns = config.settings.namespace

    def tearDown(self):
        config.settings.namespace = self.old_ns

    def test_collect_documents_all_namespaces_includes_cluster_and_ns_docs(self):
        objs = make_sample_objects()
        core = FakeCoreApi(
            pods=objs["pods"],
            services=objs["services"],
            ingresses=objs["ingresses"],
            configmaps=objs["configmaps"],
            events=objs["events"],
            nodes=objs["nodes"],
            pvs=objs["pvs"],
            pvcs=objs["pvcs"],
        )
        apps = FakeAppsApi(objs["deployments"], objs["daemonsets"], objs["statefulsets"])
        batch = FakeBatchApi(objs["jobs"], objs["cronjobs"])
        net = FakeNetApi(objs["ingresses"])

        config.settings.namespace = None  # cluster-wide
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.object(
            ingest, "get_clients", return_value=(core, apps, net, batch)
        ):
            state = StateStore(path=Path(tmpdir) / "state.json")
            docs = ingest.collect_documents(state)

        namespaces = {d["namespace"] for d in docs}
        self.assertIn("ns1", namespaces)
        self.assertIn("ns2", namespaces)
        self.assertIn("<cluster>", namespaces)

        doc_ids = {d["doc_id"] for d in docs}
        self.assertTrue(any(id_.startswith("ns1/pod/") for id_ in doc_ids))
        self.assertTrue(any(id_.startswith("cluster/persistentvolume/") for id_ in doc_ids))
        self.assertEqual(len(doc_ids), len(docs))

    def test_configmap_change_detection_emits_change_doc(self):
        cm = _ns(metadata=_ns(name="cm-a", namespace="ns1"), data={"k": "new"})
        core = FakeCoreApi(pods=[], services=[], ingresses=[], configmaps=[cm], events=[], nodes=[], pvs=[], pvcs=[])
        apps = FakeAppsApi([], [], [])
        batch = FakeBatchApi([], [])
        net = FakeNetApi([])

        config.settings.namespace = None
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.object(
            ingest, "get_clients", return_value=(core, apps, net, batch)
        ):
            state_path = Path(tmpdir) / "state.json"
            state = StateStore(path=state_path)
            state.data = {"ns1": {"cm-a": {"hash": "old", "data": {"k": "old"}}}}
            state.save()

            docs = ingest.collect_documents(state)

        change_docs = [d for d in docs if d["kind"] == "ConfigMapChange"]
        self.assertTrue(change_docs, "Expected a ConfigMapChange document")
        self.assertEqual(change_docs[0]["namespace"], "ns1")


if __name__ == "__main__":
    unittest.main()

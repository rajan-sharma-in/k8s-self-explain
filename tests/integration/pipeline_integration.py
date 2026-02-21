from __future__ import annotations

import json
import re
import subprocess
import tempfile
import textwrap
import time

import pytest
from kubernetes.client import ApiException

from brain.k8s_client import K8sClient
from brain.pipeline import run


pytestmark = pytest.mark.integration

CLUSTER_NAME = "selfexplain-it"
KUBECTL_CONTEXT = f"kind-{CLUSTER_NAME}"


def _run(cmd: list[str], timeout: int = 120, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
    return proc


def _retry(assertion_fn, timeout: int = 180, interval: float = 3.0):
    deadline = time.time() + timeout
    last_exc = None
    while time.time() < deadline:
        try:
            return assertion_fn()
        except Exception as exc:
            last_exc = exc
            time.sleep(interval)
    if last_exc:
        raise last_exc
    raise TimeoutError("retry timed out")


def _ensure_cluster():
    clusters = _run(["kind", "get", "clusters"], check=False).stdout.splitlines()
    if CLUSTER_NAME not in clusters:
        _run(["kind", "create", "cluster", "--name", CLUSTER_NAME], timeout=300)
    _run(["kubectl", "config", "use-context", KUBECTL_CONTEXT])


def _apply_manifests():
    manifest = textwrap.dedent(
        """
        apiVersion: v1
        kind: Namespace
        metadata:
          name: demo-a
        ---
        apiVersion: v1
        kind: Namespace
        metadata:
          name: demo-b
        ---
        apiVersion: v1
        kind: Namespace
        metadata:
          name: demo-c
        ---
        apiVersion: v1
        kind: ConfigMap
        metadata:
          name: crash-config
          namespace: demo-c
        data:
          mode: "crash"
        ---
        apiVersion: apps/v1
        kind: Deployment
        metadata:
          name: web
          namespace: demo-a
        spec:
          replicas: 1
          selector:
            matchLabels:
              app: web
          template:
            metadata:
              labels:
                app: web
            spec:
              containers:
              - name: web
                image: nginx:1.25
                ports:
                - containerPort: 80
        ---
        apiVersion: v1
        kind: Service
        metadata:
          name: web
          namespace: demo-a
        spec:
          selector:
            app: web
          ports:
          - port: 80
            targetPort: 80
        ---
        apiVersion: networking.k8s.io/v1
        kind: Ingress
        metadata:
          name: web-ing
          namespace: demo-a
        spec:
          rules:
          - host: demo.local
            http:
              paths:
              - path: /
                pathType: Prefix
                backend:
                  service:
                    name: web
                    port:
                      number: 80
        ---
        apiVersion: v1
        kind: Pod
        metadata:
          name: crash-pod
          namespace: demo-c
          labels:
            app: crash-pod
        spec:
          restartPolicy: Always
          containers:
          - name: crash
            image: busybox:1.36
            command:
            - sh
            - -c
            - |
              MODE=$(cat /config/mode)
              echo "mode=$MODE"
              if [ "$MODE" = "crash" ]; then
                exit 1
              fi
              sleep 3600
            volumeMounts:
            - name: config
              mountPath: /config
          volumes:
          - name: config
            configMap:
              name: crash-config
        """
    ).strip()
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
        tf.write(manifest)
        path = tf.name
    _run(["kubectl", "apply", "-f", path], timeout=180)


def _wait_for_crashloop():
    def _check():
        out = _run(
            [
                "kubectl",
                "-n",
                "demo-c",
                "get",
                "pod",
                "crash-pod",
                "-o",
                "json",
            ],
            timeout=30,
        ).stdout
        pod = json.loads(out)
        statuses = pod.get("status", {}).get("containerStatuses") or []
        if not statuses:
            raise AssertionError("container status not available yet")
        waiting = ((statuses[0].get("state") or {}).get("waiting") or {}).get("reason")
        if waiting != "CrashLoopBackOff":
            raise AssertionError(f"expected CrashLoopBackOff, got {waiting}")
        return True

    _retry(_check, timeout=240, interval=5)


@pytest.fixture(scope="module", autouse=True)
def integration_cluster():
    _ensure_cluster()
    _apply_manifests()
    _wait_for_crashloop()
    yield


def _extract_count(claim: str) -> int:
    match = re.search(r"Counted\\s+(\\d+)\\s+", claim)
    if not match:
        raise AssertionError(f"unable to parse count from claim: {claim}")
    return int(match.group(1))


def test_exists_question_returns_evidence():
    result = run("do we have ingress in demo-a")
    final = result["final"]
    execution = result["execution"]
    assert final.evidence_refs
    assert not final.non_existence_statements
    assert any(ev.get("type") in {"ingress_list", "list_summary"} for ev in execution.all_evidence)


def test_count_question_matches_kubectl():
    result = run("how many namespaces")
    final = result["final"]
    reported = _extract_count(final.claim)
    lines = [line for line in _run(["kubectl", "get", "namespaces", "--no-headers"], timeout=30).stdout.splitlines() if line.strip()]
    kubectl_count = len(lines)
    assert reported == kubectl_count


def test_diagnose_collects_pod_events_logs_and_classifies_crashloop():
    result = run("why pod crash-pod crashing in demo-c")
    execution = result["execution"]
    reflection = execution.reflections[-1]
    ev_types = {ev.get("type") for ev in execution.all_evidence}
    assert "pod_status" in ev_types
    assert "event" in ev_types
    assert "pod_logs" in ev_types
    assert reflection.diagnosis.diagnosis_class == "CrashLoopBackOff"


def test_kind_not_present_returns_negative_evidence():
    result = run("do we have kind foobarkind")
    final = result["final"]
    execution = result["execution"]
    assert any("not present in API resources" in s for s in final.non_existence_statements)
    assert any(ev.get("type") == "non_existence" for ev in execution.all_evidence)


def test_rbac_restricted_logs_gap_reported_without_guessing():
    class DenyLogsK8sClient(K8sClient):
        def get_pod_logs_tail(self, namespace: str, pod: str, container=None, lines: int = 80):
            raise ApiException(status=403, reason="forbidden: cannot get pod logs")

    restricted = DenyLogsK8sClient()
    result = run("why pod crash-pod crashing in demo-c", k8s=restricted)
    execution = result["execution"]
    final = result["final"]
    assert execution.blocked
    assert any(g.get("code") == "RBAC_DENIED" for g in execution.all_gaps)
    assert any("RBAC_DENIED" in msg for msg in final.missing_context)

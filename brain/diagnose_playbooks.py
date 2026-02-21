from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .planner import StepType


class DiagnosisPlaybook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diagnosis_class: str
    required_evidence_steps: List[StepType] = Field(default_factory=list)
    suggested_fixes: List[str] = Field(default_factory=list)
    verify_commands: List[str] = Field(default_factory=list)


class DiagnosisMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diagnosis_class: Optional[str] = None
    matched_evidence_refs: List[str] = Field(default_factory=list)
    playbook: Optional[DiagnosisPlaybook] = None


def _patch(text: str) -> str:
    return f"proposed patch:\n```yaml\n{text}\n```"


PLAYBOOKS: Dict[str, DiagnosisPlaybook] = {
    "ImagePullBackOff": DiagnosisPlaybook(
        diagnosis_class="ImagePullBackOff",
        required_evidence_steps=[StepType.GET, StepType.EVENTS],
        suggested_fixes=[
            "Validate image name/tag and registry reachability.",
            "Ensure imagePullSecrets exist and are referenced by the workload.",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      imagePullSecrets:\n"
                "      - name: regcred"
            ),
        ],
        verify_commands=[
            "kubectl describe pod <pod> -n <ns>",
            "kubectl get secret <image-pull-secret> -n <ns>",
        ],
    ),
    "CrashLoopBackOff": DiagnosisPlaybook(
        diagnosis_class="CrashLoopBackOff",
        required_evidence_steps=[StepType.GET, StepType.EVENTS, StepType.LOGS],
        suggested_fixes=[
            "Inspect container command/env and startup dependencies.",
            "Use the observed exit code to target remediation (config, network, startup command).",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      containers:\n"
                "      - name: app\n"
                "        command: [\"/app/start\"]"
            ),
        ],
        verify_commands=[
            "kubectl logs <pod> -n <ns> --previous --tail=120",
            "kubectl describe pod <pod> -n <ns>",
        ],
    ),
    "OOMKilled": DiagnosisPlaybook(
        diagnosis_class="OOMKilled",
        required_evidence_steps=[StepType.GET, StepType.EVENTS, StepType.LOGS],
        suggested_fixes=[
            "Increase memory limit/request or reduce process memory usage.",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      containers:\n"
                "      - name: app\n"
                "        resources:\n"
                "          requests:\n"
                "            memory: \"256Mi\"\n"
                "          limits:\n"
                "            memory: \"512Mi\""
            ),
        ],
        verify_commands=[
            "kubectl describe pod <pod> -n <ns> | rg -n \"OOMKilled|Last State\"",
            "kubectl top pod <pod> -n <ns>",
        ],
    ),
    "ProbeFailed": DiagnosisPlaybook(
        diagnosis_class="ProbeFailed",
        required_evidence_steps=[StepType.GET, StepType.EVENTS, StepType.LOGS],
        suggested_fixes=[
            "Align liveness/readiness probes with actual startup and health behavior.",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      containers:\n"
                "      - name: app\n"
                "        readinessProbe:\n"
                "          httpGet:\n"
                "            path: /healthz\n"
                "            port: 8080\n"
                "          initialDelaySeconds: 10\n"
                "          periodSeconds: 5"
            ),
        ],
        verify_commands=[
            "kubectl describe pod <pod> -n <ns> | rg -n \"Unhealthy|probe\"",
            "kubectl logs <pod> -n <ns> --tail=120",
        ],
    ),
    "MountError": DiagnosisPlaybook(
        diagnosis_class="MountError",
        required_evidence_steps=[StepType.GET, StepType.EVENTS],
        suggested_fixes=[
            "Verify referenced PVC/Secret/ConfigMap exists and is readable.",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      volumes:\n"
                "      - name: app-config\n"
                "        configMap:\n"
                "          name: app-config"
            ),
        ],
        verify_commands=[
            "kubectl describe pod <pod> -n <ns> | rg -n \"FailedMount|MountVolume\"",
            "kubectl get pvc -n <ns>",
        ],
    ),
    "PermissionDenied": DiagnosisPlaybook(
        diagnosis_class="PermissionDenied",
        required_evidence_steps=[StepType.GET, StepType.EVENTS, StepType.LOGS],
        suggested_fixes=[
            "Grant missing RBAC permissions or adjust service account usage.",
            _patch(
                "apiVersion: rbac.authorization.k8s.io/v1\n"
                "kind: Role\n"
                "metadata:\n"
                "  name: app-reader\n"
                "rules:\n"
                "- apiGroups: [\"\"]\n"
                "  resources: [\"pods\", \"events\"]\n"
                "  verbs: [\"get\", \"list\", \"watch\"]"
            ),
        ],
        verify_commands=[
            "kubectl auth can-i get pods --as=system:serviceaccount:<ns>:<sa> -n <ns>",
            "kubectl describe pod <pod> -n <ns>",
        ],
    ),
    "PendingScheduling": DiagnosisPlaybook(
        diagnosis_class="PendingScheduling",
        required_evidence_steps=[StepType.GET, StepType.EVENTS],
        suggested_fixes=[
            "Inspect node selectors, taints/tolerations, and requested resources.",
            _patch(
                "spec:\n"
                "  template:\n"
                "    spec:\n"
                "      tolerations:\n"
                "      - key: \"workload\"\n"
                "        operator: \"Equal\"\n"
                "        value: \"batch\"\n"
                "        effect: \"NoSchedule\""
            ),
        ],
        verify_commands=[
            "kubectl describe pod <pod> -n <ns> | rg -n \"FailedScheduling|0/\"",
            "kubectl describe node <node>",
        ],
    ),
}


def classify_diagnosis(
    evidence_items: List[dict],
    gaps: List[dict],
) -> DiagnosisMatch:
    corpus: List[str] = []
    refs: List[str] = []
    for item in evidence_items:
        refs.append(str(item.get("evidence_id", "")))
        chunk = " ".join(
            [
                str(item.get("type", "")),
                str(item.get("content", "")),
                str((item.get("subject") or {}).get("kind", "")),
            ]
        )
        corpus.append(chunk.lower())

    gap_codes = [str(g.get("code", "")).upper() for g in gaps]
    gap_text = " ".join(str(g.get("message", "")) for g in gaps).lower()
    text = " ".join(corpus)

    detected: Optional[str] = None
    if any(c in {"PERMISSION_DENIED", "RBAC_DENIED", "FORBIDDEN"} for c in gap_codes) or "permission denied" in text or "permission denied" in gap_text:
        detected = "PermissionDenied"
    elif "imagepullbackoff" in text or "errimagepull" in text:
        detected = "ImagePullBackOff"
    elif "oomkilled" in text or "out of memory" in text:
        detected = "OOMKilled"
    elif "crashloopbackoff" in text or "back-off restarting failed container" in text:
        detected = "CrashLoopBackOff"
    elif "probe failed" in text or "readiness probe failed" in text or "liveness probe failed" in text or "unhealthy" in text:
        detected = "ProbeFailed"
    elif "failedmount" in text or "mountvolume" in text or "unable to attach or mount volumes" in text:
        detected = "MountError"
    elif "failedscheduling" in text or "unschedulable" in text or "0/" in text and "nodes are available" in text:
        detected = "PendingScheduling"

    if not detected:
        return DiagnosisMatch(diagnosis_class=None, matched_evidence_refs=[])
    return DiagnosisMatch(
        diagnosis_class=detected,
        matched_evidence_refs=[r for r in refs if r],
        playbook=PLAYBOOKS.get(detected),
    )

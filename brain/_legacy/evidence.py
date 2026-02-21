from __future__ import annotations

from .capability_model import ClusterCapabilityModel
from ..executor import EvidenceBundle, execute_plan
from ..k8s_client import K8sClient
from ..planner import Plan


def build_evidence(plan: Plan, k8s: K8sClient, vector_client=None) -> EvidenceBundle:
    """
    Backward-compatible wrapper around the new step executor.
    """
    if not hasattr(plan, "objective"):
        raise ValueError("Plan must include an objective for evidence execution")
    capability_model = ClusterCapabilityModel.from_k8s(k8s)
    return execute_plan(
        plan=plan,
        objective=plan.objective,
        k8s=k8s,
        capability_model=capability_model,
        round_index=1,
    )

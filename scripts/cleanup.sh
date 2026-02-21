#!/usr/bin/env bash
set -euo pipefail

# Full cleanup helper for the self-explain workshop.
# Removes local venv/state, kills port-forward on Qdrant port, and deletes the kind cluster.

CLUSTER=${CLUSTER:-selfexplain}
NAMESPACE=${NAMESPACE:-demo-aiops}
QDRANT_PORT=${QDRANT_PORT:-6333}
STATE_FILE=${BRAIN_STATE_FILE:-.brain_state.json}

log() { echo "[cleanup] $*"; }

log "Killing any process listening on tcp:${QDRANT_PORT} (port-forward, qdrant, etc.)"
if command -v lsof >/dev/null 2>&1; then
  PIDS=$(lsof -ti tcp:${QDRANT_PORT} || true)
  if [ -n "${PIDS}" ]; then
    kill ${PIDS} || true
  fi
else
  log "lsof not found; skipping port kill"
fi

log "Removing virtualenv (.venv) if present"
rm -rf .venv

log "Removing brain state file (${STATE_FILE}) if present"
rm -f "${STATE_FILE}"

log "Deleting namespace ${NAMESPACE} (best-effort)"
kubectl delete namespace "${NAMESPACE}" --ignore-not-found || true

log "Deleting kind cluster ${CLUSTER} (best-effort)"
kind delete cluster --name "${CLUSTER}" || true

log "Cleanup complete"

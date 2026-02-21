#!/usr/bin/env bash
set -euo pipefail

# End-to-end setup script for the self-explain brain.
# Ensures cluster is up, deps installed, Qdrant port-forwarded, and initial ingest done.

CLUSTER=${CLUSTER:-selfexplain}
NAMESPACE=${NAMESPACE:-demo-aiops}
QDRANT_LOCAL_PORT=${QDRANT_LOCAL_PORT:-7000}
QDRANT_SVC_PORT=${QDRANT_SVC_PORT:-6333}
K8S_NS=${K8S_NS:-demo-aiops}
ASK_QUESTION=${ASK_QUESTION:-}

log() { echo "[setup] $*"; }

is_supported_python() {
  local py="$1"
  "${py}" - <<'PY' >/dev/null 2>&1
import sys
major, minor = sys.version_info[:2]
raise SystemExit(0 if (major == 3 and 10 <= minor <= 13) else 1)
PY
}

select_python() {
  local candidate
  if [ -n "${PYTHON:-}" ]; then
    if command -v "${PYTHON}" >/dev/null 2>&1 && is_supported_python "${PYTHON}"; then
      echo "${PYTHON}"
      return 0
    fi
    log "PYTHON=${PYTHON} is not supported. Need Python 3.10-3.13."
    return 1
  fi

  for candidate in python3.11 python3.12 python3.13 python3; do
    if command -v "${candidate}" >/dev/null 2>&1 && is_supported_python "${candidate}"; then
      echo "${candidate}"
      return 0
    fi
  done
  return 1
}

PYTHON_BIN="$(select_python)" || {
  log "No supported Python found. Install Python 3.11 (or 3.10-3.13) and rerun."
  exit 1
}
log "Using Python interpreter: ${PYTHON_BIN}"

# 1) Ensure kind cluster + manifests
if ! kubectl config current-context >/dev/null 2>&1; then
  log "No kube context; creating kind cluster ${CLUSTER} and deploying stack"
  make up
else
  if ! kubectl get ns "${K8S_NS}" >/dev/null 2>&1; then
    log "Namespace ${K8S_NS} missing; bringing up stack"
    make up
  fi
fi

# Make sure we're on the right context
kubectl config use-context kind-${CLUSTER} >/dev/null 2>&1 || true

# 2) Ensure venv and deps
log "Ensuring venv and Python deps"
make deps PYTHON="${PYTHON_BIN}"

# 3) Port-forward Qdrant
log "Port-forwarding Qdrant svc/${K8S_NS}: qdrant ${QDRANT_LOCAL_PORT}:${QDRANT_SVC_PORT}"
if lsof -ti tcp:${QDRANT_LOCAL_PORT} >/dev/null 2>&1; then
  lsof -ti tcp:${QDRANT_LOCAL_PORT} | xargs kill || true
fi
kubectl -n "${K8S_NS}" port-forward svc/qdrant ${QDRANT_LOCAL_PORT}:${QDRANT_SVC_PORT} >/tmp/pf-qdrant.log 2>&1 &
PF_PID=$!
sleep 2
if ! kill -0 ${PF_PID} >/dev/null 2>&1; then
  log "Port-forward failed; see /tmp/pf-qdrant.log"
  exit 1
fi
log "Port-forward PID ${PF_PID} (logs: /tmp/pf-qdrant.log)"

export QDRANT_URL="http://localhost:${QDRANT_LOCAL_PORT}"
log "QDRANT_URL=${QDRANT_URL}"

# 4) Ingest
if [ "${MEMORY_ENABLED:-false}" = "true" ]; then
  log "Running ingest (namespace=${NAMESPACE})"
  NAMESPACE="${NAMESPACE}" make ingest
else
  log "Skipping ingest (set MEMORY_ENABLED=true to enable semantic memory ingest)"
fi

# 5) Optional ask
if [ -n "${ASK_QUESTION}" ]; then
  log "Asking: ${ASK_QUESTION}"
  .venv/bin/python -m brain.ask_cli "${ASK_QUESTION}"
fi

log "Setup complete. To stop port-forward: kill ${PF_PID}"

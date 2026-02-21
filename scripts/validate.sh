#!/usr/bin/env bash
set -euo pipefail

ns=demo-aiops
pass=true

note() { echo "[INFO] $*"; }
fail() { echo "[FAIL] $*"; pass=false; }

if ! kubectl get ns "$ns" >/dev/null 2>&1; then
  fail "Namespace $ns missing (run make up)"
else
  note "Namespace $ns present"
fi

for deploy in fake-db qdrant payment-api billing-api; do
  if kubectl -n "$ns" get deploy "$deploy" >/dev/null 2>&1; then
    ready=$(kubectl -n "$ns" get deploy "$deploy" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo 0)
    if [[ "${ready:-0}" -ge 1 ]]; then
      note "Deployment $deploy ready"
    else
      fail "Deployment $deploy not ready"
    fi
  else
    fail "Deployment $deploy missing"
  fi
done

current_host=$(kubectl -n "$ns" get configmap app-config -o jsonpath='{.data.DB_HOST}' 2>/dev/null || echo "")
if [[ "$current_host" == "fake-db" ]]; then
  note "ConfigMap DB_HOST is healthy ($current_host)"
else
  fail "ConfigMap DB_HOST is $current_host (expected fake-db)"
fi

echo "--- Cluster snapshot ---"
kubectl -n "$ns" get pods,svc,ingress

echo "--- Sample question ---"
if curl -fsS "http://localhost:7007/healthz" >/dev/null 2>&1; then
  curl -fsS -X POST "http://localhost:7007/ask" -H 'Content-Type: application/json' \
    -d '{"q":"Which Ingress handles /api/v1/payment?"}' | sed 's/^/[BRAIN] /'
else
  note "Brain API not running on localhost:7007; start it with 'make brain'"
fi

if $pass; then
  echo "VALIDATE: PASS"
else
  echo "VALIDATE: FAIL"
  exit 1
fi

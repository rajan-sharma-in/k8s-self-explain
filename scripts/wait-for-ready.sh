#!/usr/bin/env bash
set -euo pipefail

ns=demo-aiops
for deploy in fake-db payment-api billing-api embed qdrant; do
  echo "Waiting for deployment/$deploy ..."
  kubectl -n "$ns" rollout status deployment/$deploy --timeout=120s
done
kubectl -n "$ns" get pods -o wide

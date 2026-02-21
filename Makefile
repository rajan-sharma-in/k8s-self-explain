CLUSTER := selfexplain
NS := demo-aiops
K8S_DIR := k8s
IMAGE_DIRS := apps/payment-api apps/billing-api embed-server
PYTHON ?= $(shell command -v python3.11 2>/dev/null || command -v python3.12 2>/dev/null || command -v python3.13 2>/dev/null || command -v python3)
VENVDIR := .venv
BRAIN_PORT ?= 7007

.PHONY: up down status break fix pf-qdrant brain ask validate build load-images apply ensure-kind venv deps clean test test-integration ingest ingest-watch eval eval-llm eval-loop

up: ensure-kind build load-images apply
	./scripts/wait-for-ready.sh

ensure-kind:
	@if ! kind get clusters | grep -q $(CLUSTER); then \
		echo "Creating kind cluster $(CLUSTER)..."; \
		kind create cluster --name $(CLUSTER) --config kind/cluster.yaml; \
	fi
	@kubectl config use-context kind-$(CLUSTER)

build:
	@for dir in $(IMAGE_DIRS); do \
		img=$$(basename $$dir); \
		echo "Building $$img from $$dir"; \
		docker build -t $$img:local $$dir; \
	done

load-images:
	@for dir in $(IMAGE_DIRS); do \
		img=$$(basename $$dir); \
		echo "Loading $$img into kind"; \
		kind load docker-image $$img:local --name $(CLUSTER); \
	done

apply:
	kubectl apply -f $(K8S_DIR)

status:
	kubectl -n $(NS) get pods,svc,ingress -o wide

break:
	kubectl -n $(NS) patch configmap app-config -p '{"data":{"DB_HOST":"fake-db-broken"}}'
	kubectl -n $(NS) rollout restart deploy/payment-api deploy/billing-api
	@echo "Waiting for CrashLoopBackOff..."
	@for i in $$(seq 1 20); do \
		if kubectl -n $(NS) get pods | grep -q CrashLoopBackOff; then \
			echo "Pods are crashing as expected"; break; \
		fi; \
		sleep 3; \
	done

fix:
	kubectl -n $(NS) patch configmap app-config -p '{"data":{"DB_HOST":"fake-db"}}'
	kubectl -n $(NS) rollout restart deploy/payment-api deploy/billing-api
	./scripts/wait-for-ready.sh

pf-qdrant:
	kubectl -n $(NS) port-forward svc/qdrant 6333:6333

venv:
	@if [ -x $(VENVDIR)/bin/python ]; then \
		VENV_PY_VER=$$($(VENVDIR)/bin/python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'); \
		case $$VENV_PY_VER in 3.10|3.11|3.12|3.13) ;; \
			*) echo "Existing $(VENVDIR) uses Python $$VENV_PY_VER (unsupported for pinned deps). Recreating."; rm -rf $(VENVDIR);; \
		esac; \
	fi
	@$(PYTHON) -c 'import sys; m,n=sys.version_info[:2]; raise SystemExit(0 if (m==3 and 10 <= n <= 13) else "Unsupported Python %d.%d. Use Python 3.10-3.13 (recommended: 3.11)."%(m,n))'
	@if [ ! -d $(VENVDIR) ]; then $(PYTHON) -m venv $(VENVDIR); fi

deps: venv
	$(VENVDIR)/bin/pip install --upgrade pip
	$(VENVDIR)/bin/pip install -r brain/requirements.txt

brain: deps
	BRAIN_PORT=$(BRAIN_PORT) $(VENVDIR)/bin/uvicorn brain.api:app --host 0.0.0.0 --port $(BRAIN_PORT)

ask: deps
	@if [ -z "$(Q)" ]; then echo "Usage: make ask Q='your question'"; exit 1; fi
	BRAIN_PORT=$(BRAIN_PORT) $(VENVDIR)/bin/python -m brain.ask_cli "$(Q)"

ingest: deps
	$(VENVDIR)/bin/python -m brain.memory_ingest_cli

ingest-watch: deps
	$(VENVDIR)/bin/python -m brain.memory_ingest_cli --watch

validate:
	./scripts/validate.sh

down:
	kind delete cluster --name $(CLUSTER) || true

clean:
	rm -rf $(VENVDIR)

test: deps
	BRAIN_TEST_MODE=1 $(VENVDIR)/bin/python -m unittest -q

test-integration: deps
	$(VENVDIR)/bin/pytest -m integration -q tests/integration/pipeline_integration.py

eval: deps
	LLM_SELECTOR_PROVIDER=none $(VENVDIR)/bin/python -m brain.eval.run_suite --threshold 0.98

eval-llm: deps
	$(VENVDIR)/bin/python -m brain.eval.run_suite --llm --threshold 0.98

eval-loop: deps
	LLM_SELECTOR_PROVIDER=none $(VENVDIR)/bin/python -m brain.eval.auto_fix_loop --threshold 0.98 --max-iterations 10

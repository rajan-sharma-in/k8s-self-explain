# Self-Explaining Cluster Architecture

This document describes the Option 3 runtime path used by `brain/`:
`classify + normalize -> template selection -> deterministic executor -> optional rewrite`.

## High-level components
- **Brain API (`brain.api`)**
  - Endpoints: `/ask`, `/capabilities`, `/debug/latency`.
  - Returns evidence-backed claims, gaps, verify commands, and routing diagnostics.
- **Routing core**
  - `input_classifier`: detects input type (`QUESTION|LOGS|KUBECTL_OUTPUT|YAML|MIXED`).
  - `normalizer`: maps broad phrasings to canonical intents plus deterministic filters.
  - `llm_selector`: LLM-first when needed, with strict schema validation and deterministic fallback.
- **Planner + executor**
  - Compiles a strict step DSL (no arbitrary shell or kubectl execution).
  - Executes Kubernetes reads and deterministic aggregation only.
- **Semantic memory (optional)**
  - Qdrant + embedding provider for historical/similarity queries.
  - Never replaces live deterministic evidence for cluster truth.

## Request -> response sequence (`/ask`)
```mermaid
sequenceDiagram
    participant User
    participant API as FastAPI (/ask)
    participant Router as classifier+normalizer+selector
    participant Planner as planner
    participant Exec as deterministic executor
    participant Mem as semantic memory (optional)

    User->>API: POST /ask {"q":"how many pods in error stage?"}
    API->>Router: classify + normalize
    Router->>Router: deterministic route if high-confidence inventory/health
    Router->>Router: otherwise LLM selection (strict budget/circuit)
    Router-->>Planner: template + validated params
    Planner-->>Exec: strict plan steps
    Exec->>Mem: memory search/timeline (only for memory templates or enabled log assists)
    Exec-->>API: evidence + gaps + verify commands
    API-->>User: claim + evidence refs + routing/debug fields
```

## Routing policy
1) `input_classifier` tags payload type and extracts obvious resource hints.  
2) `normalizer` emits canonical intent + filters (for example, `bad_pods=true` for "error stage").  
3) Contradiction rules preserve nouns and map invalid concept pairs to deterministic derived templates (for example, `service + error stage` -> `SERVICES_WITHOUT_ENDPOINTS`).  
4) If normalizer confidence is high and a top candidate route exists, selection is deterministic and bypasses LLM.  
5) Otherwise `llm_selector` runs with strict JSON schema, timeout budget, and circuit breaker.  
6) Any invalid/slow LLM result falls back to deterministic selection quickly.

## Ingestion loop (cluster → Qdrant)
```mermaid
flowchart TD
    subgraph Host
      I[brain.ingest --watch] -->|kubeconfig ctx kind-selfexplain| KAPI[Kubernetes API]
      KAPI --> P[Collect pods/deployments/services/ingresses/configmaps/events]
      P --> H[hash_embed(text) -> 384-d vector]
      H --> U[Upsert to Qdrant (UUID point IDs)]
      U --> Q[Qdrant collection "docs"]
    end
```

### Document format (per fact)
- `id`: deterministic UUIDv5 derived from logical `doc_id` (e.g., `pod/payment-api-xyz`).
- `vector`: 384-dim normalized hash embedding of the text.
- `payload`: kind-specific fields (`kind`, `namespace`, `name`, `ts`, `text`, `tags`).

### Collection lifecycle
- On startup the brain calls `ensure_collection("docs")`; if missing, it creates with cosine distance and vector size 384.
- Ingest repeats every `INGEST_INTERVAL` seconds (default 10). State about ConfigMap hashes is persisted in `.brain_state.json` to emit `ConfigMapChange` docs.

## Failure modes and signals
- **Port-forward missing:** brain or ingestor sees `Connection refused` to `localhost:6333`. Fix: run `make pf-qdrant`.
- **Vector upsert schema errors:** resolved by using UUID ids (see `brain/qdrant_store.py`).
- **Crash loops in services:** ingestor captures pod status and recent crash logs; Qdrant then surfaces them as evidence for `/ask`.
- **Bad ConfigMap values:** ingestor records `ConfigMapChange` documents; `/ask` can cite them.

## Operational commands (happy path)
- `make up` → create cluster, build/load local images, apply manifests.
- `make pf-qdrant` → expose Qdrant.
- `make ingest-watch` → continuous ingestion.
- `make brain` → start FastAPI on `BRAIN_PORT` (default 7007).
- `make ask Q="..."` → send question using the local brain.

## Data flow summary
1) User question -> classifier/normalizer -> template routing.  
2) Template -> strict plan DSL -> deterministic Kubernetes evidence collection/aggregation.  
3) Composer generates claim + missing context + verify commands from evidence only.  
4) Optional semantic memory adds historical context when enabled/ready.

## Evaluation loop
- `brain/eval/questions.json` contains a large multi-category question suite (300+ records) with expected intent, allowed templates, and oracle type.
- `python -m brain.eval.run_suite` runs the suite against direct pipeline execution (default deterministic mode, `LLM_SELECTOR_PROVIDER=none`), writes:
  - `artifacts/eval/<timestamp>/cases.jsonl`
  - `artifacts/eval/<timestamp>/summary.json`
  - `artifacts/eval/<timestamp>/report.md`
- `python -m brain.eval.auto_fix_loop` runs a bounded iterative loop (max 10) and applies only safe deterministic fixes to eval expectations (allowed-template relaxation for equivalent routes), then re-runs.

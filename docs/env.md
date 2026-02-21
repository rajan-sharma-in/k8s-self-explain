# Environment Variables

## Core
- `BRAIN_PORT` (default `7007`)
- `NAMESPACE` (default `demo-aiops`)
- `QDRANT_URL` (default `http://localhost:6333`)
- `QDRANT_COLLECTION` (default `docs`)

## LLM Selector / Rewriter
- `LLM_SELECTOR_PROVIDER` = `openai|azure|bedrock|gemini|ollama|none`
- `LLM_SELECTOR_ENDPOINT`
- `LLM_SELECTOR_MODEL`
- `LLM_SELECTOR_API_KEY`
- `LLM_SELECTOR_TIMEOUT_S` (default `1.5`)
- `LLM_SELECTOR_HEALTH_TIMEOUT_S`
- `LLM_BUDGET_MS` (default `1500`)
  - Shared budget for selector + optional rewrite; when exhausted, deterministic fallback is used.
- `LLM_REWRITE_PROVIDER` (optional)
- `LLM_REWRITE_ENDPOINT`
- `LLM_REWRITE_MODEL`
- `LLM_REWRITE_TIMEOUT_S` (default `1.0`)

## Input Routing
- No env var required for classifier.
- `/ask` response includes `input_classification` (`QUESTION|LOGS|KUBECTL_OUTPUT|YAML|MIXED`) for routing diagnostics.
- `/ask` response includes `normalized_query` with deterministic contradiction-aware routing info:
  - `primary_kind`, `intent`, `candidate_routes`, `contradictions`, `deterministic_high_confidence`.

## Semantic Memory
- `MEMORY_ENABLED=true|false` (default `false`)
- `MEMORY_WRITE_ENABLED=true|false` (default `false`)
- `MEMORY_TOP_K` (default `6`)
- `MEMORY_TIMEWINDOW_DEFAULT_DAYS` (default `7`)
- `MEMORY_TIMEOUT_S` (default `2.0`)
- `MAX_MEMORY_DOCS_PER_RUN` (default `40`)
- `ALLOW_DIM_MISMATCH=true|false` (default `false`)

## Embeddings
- `EMBEDDINGS_PROVIDER=openai|local_http|none` (default `none`)
- `OPENAI_API_KEY` (for `openai` embeddings)
- `OPENAI_EMBEDDINGS_MODEL` (default `text-embedding-3-small`)
- `OPENAI_EMBEDDINGS_ENDPOINT` (default `https://api.openai.com/v1`)
- `EMBEDDING_ENDPOINT` (for `local_http`, e.g. `http://embed:8080/v1/embeddings`)
- `EMBEDDING_MODEL` (default `intfloat/e5-small-v2`)
- `EMBEDDING_DIMENSION` (default `384`)

## Evaluation
- `make eval` runs deterministic suite (`LLM_SELECTOR_PROVIDER=none`) using `brain/eval/questions.json`.
- `make eval-llm` runs the same suite with configured selector provider.
- `make eval-loop` runs bounded safe auto-fix loop over eval expectations and stores outputs under `artifacts/eval/loop-*`.

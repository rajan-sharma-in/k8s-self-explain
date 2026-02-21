## Objective -> Plan -> Execute -> Reflect (Evidence-First)

Canonical runtime flow:

```
question
  -> deterministic input classifier (QUESTION | LOGS | KUBECTL_OUTPUT | YAML | MIXED)
  -> LLM template selector (template_id + params JSON) OR deterministic fallback
  -> planner.compile_template (strict step DSL graph)
  -> executor (deterministic read-only primitives: K8s + memory primitives)
  -> reflect (satisfied / blocked / next-step)
  -> composer (claim + evidence refs + gaps + next steps + verify commands)
  -> optional explainer rewrite (wording-only)
```

### Canonical entrypoints
- `brain/pipeline.py` (`run(question)`) is the single source of truth.
- `brain/api.py` exposes:
  - `POST /ask`
  - `GET /capabilities` (discovery summary + coverage report + prerequisites + memory readiness)
  - `GET /debug/latency` (stage timing including selector/k8s/memory checks)
- `brain/ask_cli.py` calls the API and prints evidence-first output.
- `brain/answer.py` is legacy compatibility only and delegates to `brain.pipeline.run`.
- `brain/memory_ingest_cli.py` ingests cluster snapshots into canonical semantic memory.

### Evidence-first contract
Every final answer includes:
- `claim`
- `evidence_refs`
- `missing_context`
- `next_steps`
- `verify_commands`
- `non_existence` statements when applicable

The system is read-only. Any remediation is emitted as `proposed patch` text; nothing is applied.

### LLM selector contract
- Selector env (canonical):
  - `LLM_SELECTOR_PROVIDER=openai|azure|bedrock|gemini|ollama|none`
  - `LLM_SELECTOR_ENDPOINT=...`
  - `LLM_SELECTOR_MODEL=...`
  - `LLM_SELECTOR_TIMEOUT_S=1.5`
  - `LLM_SELECTOR_HEALTH_TIMEOUT_S=4.0` (optional; if unset, auto-derived)
  - `LLM_BUDGET_MS=1500`
- Optional rewrite env:
  - `LLM_REWRITE_PROVIDER=...`
  - `LLM_REWRITE_ENDPOINT=...`
  - `LLM_REWRITE_MODEL=...`
  - `LLM_REWRITE_TIMEOUT_S=1.0`
  - `LLM_REWRITE_HEALTH_TIMEOUT_S=2.0` (optional)
- Backward-compatible aliases are still accepted:
  - `TEMPLATE_LLM_ENDPOINT`
  - `EXPLAINER_LLM_ENDPOINT`
- Selector must output strict JSON:
  - `template_id`
  - `params`
  - `confidence`
- Invalid/timeout/low-confidence selector responses fall back to deterministic selection.
- Selector guardrails/repair enforce:
  - yes/no phrasing -> `EXISTS_RESOURCE` unless list/count explicitly requested
  - namespace stopword repair (`we`, `any`, `all`, etc. are never used as namespace)
  - derived query routing (`NAMESPACES_WITHOUT_PODS`, `SERVICES_WITHOUT_ENDPOINTS`, `PODS_WITH_ANNOTATION`)
  - log payload routing (`LOG_EXPLAIN`, `LOG_VALIDATE_POD`)
- `/ask` always returns selection trace:
  - `selection.mode` (`llm` or `fallback`)
  - `selection.template_id`
  - `selection.confidence`
  - `selection.params` (sanitized)
  - `selection.llm_error`
  - `selection.latency_ms`
  - `selection.input_type`
  - `selection.derived_intent`
  - `input_classification` (top-level in `/ask` response)
  - `timing_ms` stage breakdown
  - `trace.request_id`

### Semantic memory (canonical path)
- Semantic templates in `brain/templates/templates.json`:
  - `SEMANTIC_SEARCH`
  - `SIMILAR_INCIDENTS`
  - `WHAT_CHANGED_RESOURCE`
- New plan primitives (whitelisted):
  - `MEMORY_CHECK`, `MEMORY_SEARCH`, `MEMORY_TIMELINE`, `LOG_PARSE`
- Derived deterministic templates:
  - `NAMESPACES_WITHOUT_PODS`
  - `SERVICES_WITHOUT_ENDPOINTS`
  - `PODS_WITH_ANNOTATION`
- Log-first templates:
  - `LOG_EXPLAIN`
  - `LOG_VALIDATE_POD`
- Truth answers (`EXISTS/COUNT/LIST/DESCRIBE/DIAGNOSE`) remain live K8s reads.
- Secrets are redacted before memory storage; only safe metadata is stored.
- If memory is not ready, the answer includes explicit gaps (`MEMORY_NOT_READY`) and actionable next steps.

### Latency Debugging
- Use `POST /ask?debug=1` to return full trace annotations and timing breakdown.
- CLI supports `--debug` to print `timing_ms`:
  - `python -m brain.ask_cli "how many namespace we have?" --debug`
- New endpoint for self-diagnosis:
  - `curl -s http://localhost:7007/debug/latency | jq`
- Built-in self-test for the exact question:
  - `python -m brain.self_test_latency --question "how many namespace we have?"`
- Fast fallback sanity check (LLM down/slow should still answer):
  - `LLM_SELECTOR_PROVIDER=none python -m brain.ask_cli "do we have any secrets?" --debug`
- Derived routing sanity check:
  - `python -m brain.ask_cli "do we have any namespace that does not have pods?" --debug`
- Log routing sanity check:
  - `python -m brain.ask_cli "Warning FailedScheduling pod/demo-a insufficient memory. why this happening?" --debug --timeout 25`

### Key modules
- `brain/objective.py` — objective extraction and constraints (including group-by namespace).
- `brain/planner.py` — strict plan DSL + deterministic templates (`EXISTS`, `COUNT`, `LIST`, `DESCRIBE`, `DIAGNOSE_*`, `DIFF`, `CAPABILITIES`).
- `brain/memory/*` — canonical semantic memory (store/embed/normalize/redact/ingest/retrieve).
- `brain/resolver.py` — cross-namespace name resolution (`RESOLVED`, `AMBIGUOUS`, `NOT_FOUND`).
- `brain/k8s_client.py` — discovery + universal read-only primitives (`list_any`, `get_any`).
- `brain/executor.py` — deterministic step execution with gap reporting.
- `brain/reflect.py` — iterative satisfaction/blocking logic.
- `brain/capabilities_report.py` — cluster coverage + prerequisites recommendations.
- `brain/composer.py` — final structured answer synthesis from evidence.

Legacy/non-canonical modules are isolated under `brain/_legacy/`.
`brain/_legacy` is deprecated and not used by `/ask`.

### Test commands
- Unit tests (default):
  - `make test`
  - `python3 -m unittest -q`
- Integration tests (kind cluster):
  - `make test-integration`
  - `pytest -m integration -q tests/integration/pipeline_integration.py`

### Evaluation commands
- Deterministic routing/evidence eval (~300 questions):
  - `make eval`
  - `python -m brain.eval.run_suite`
- LLM-enabled eval (optional):
  - `make eval-llm`
  - `python -m brain.eval.run_suite --llm`
- Bounded auto-fix loop over eval expectations:
  - `make eval-loop`
  - `python -m brain.eval.auto_fix_loop`

### Ingest commands
- `make ingest` (single semantic memory ingest run)
- `make ingest-watch` (continuous ingest loop)

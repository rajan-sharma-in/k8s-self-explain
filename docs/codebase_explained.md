# Codebase Explained (Read-Only Analysis)

This document explains how the repository works **today** based on direct code inspection only.  
No code was changed while preparing this report.

---

## A) Repo Map

### A.1 Important `brain/` modules

- `brain/api.py` - FastAPI app, `/ask`, `/capabilities`, `/debug/latency` routes.  
  Evidence: `brain/api.py:18`, `brain/api.py:27`, `brain/api.py:149`, `brain/api.py:165`.
- `brain/pipeline.py` - canonical runtime orchestrator (`run(question)`), end-to-end Objective -> Plan -> Execute -> Reflect -> Compose (+ optional rewrite).  
  Evidence: `brain/pipeline.py:30-109`.
- `brain/llm_selector.py` - LLM-first template selection, strict selection schema, fallback selector, optional rewrite helper.  
  Evidence: `brain/llm_selector.py:84-121`, `brain/llm_selector.py:408-579`, `brain/llm_selector.py:582-658`.
- `brain/templates/templates.json` + `brain/templates/registry.py` - template catalog and schema validation utilities.  
  Evidence: `brain/templates/templates.json:1-238`, `brain/templates/registry.py:29-143`.
- `brain/planner.py` - Plan DSL models, step whitelist, template compiler (`compile_template`), deterministic fallback planner.  
  Evidence: `brain/planner.py:15-31`, `brain/planner.py:204-622`, `brain/planner.py:673-735`.
- `brain/executor.py` - deterministic execution of DSL primitives, evidence/gap generation, iterative execute+reflect loop entrypoints.  
  Evidence: `brain/executor.py:270-764`, `brain/executor.py:767-943`.
- `brain/reflect.py` - objective satisfaction/blocking checks, next-step proposal, diagnosis classification hook.  
  Evidence: `brain/reflect.py:36-142`.
- `brain/composer.py` - turns evidence/gaps/reflection into final structured answer sections.  
  Evidence: `brain/composer.py:67-238`.
- `brain/capability_model.py` - discovery-derived capability model, alias resolution, `is_kind_supported`.  
  Evidence: `brain/capability_model.py:80-201`.
- `brain/k8s_client.py` - Kubernetes read client abstraction (`discover_api_resources`, `list_any`, `get_any`, events/logs helpers).  
  Evidence: `brain/k8s_client.py:220-287`, `brain/k8s_client.py:288-359`, `brain/k8s_client.py:427-433`.
- `brain/capabilities_report.py` - coverage and prerequisites report generation.  
  Evidence: `brain/capabilities_report.py:22-77`, `brain/capabilities_report.py:108-213`.
- `brain/objective.py` - deterministic objective extraction used by fallback and repair paths.  
  Evidence: `brain/objective.py:64-107`, `brain/objective.py:244-291`.
- `brain/config.py` - env-driven settings and defaults for selector/rewrite/timeouts and legacy compatibility aliases.  
  Evidence: `brain/config.py:13-132`.
- `brain/answer.py` - legacy compatibility wrapper delegating to canonical pipeline.  
  Evidence: `brain/answer.py:25-55`.
- `brain/__init__.py` - intentionally minimal; no side-effect imports.  
  Evidence: `brain/__init__.py:1-7`.

### A.2 Legacy/isolation modules

- `brain/_legacy/*` contains old ingest/vector/search stack and compatibility helpers.  
  Evidence: `brain/_legacy/__init__.py:1`, `brain/_legacy/ingest.py:355-387`, `brain/_legacy/qdrant_store.py:11-51`.
- Canonical runtime modules do not import `_legacy` modules directly (except tests and compatibility wrappers).  
  Evidence: `rg _legacy` results show usage mainly in `tests/legacy` and legacy folder itself; canonical call path uses `brain/pipeline.py`, `brain/api.py`, `brain/ask_cli.py`.

### A.3 Runtime entrypoints

- API server entrypoint route handler: `POST /ask`.  
  Evidence: `brain/api.py:27-141`.
- API health and diagnostics: `/healthz`, `/capabilities`, `/debug/latency`.  
  Evidence: `brain/api.py:144-246`.
- CLI entrypoint: `python -m brain.ask_cli` -> `main()`.  
  Evidence: `brain/ask_cli.py:43-107`.
- Canonical function entrypoint: `brain.pipeline.run(question)`.  
  Evidence: `brain/pipeline.py:30-109`.
- Legacy answer entrypoint preserved: `AnswerEngine.ask()` delegates to pipeline.  
  Evidence: `brain/answer.py:31-55`.
- Legacy ingestion entrypoint (not canonical): `brain._legacy.ingest.main()`.  
  Evidence: `brain/_legacy/ingest.py:375-387`.

### A.4 Test entrypoints

- Unit tests (unittest): `tests/test_pipeline.py`, `tests/test_selector_templates.py`, `tests/test_answer.py`.  
  Evidence: file headers and class definitions in those files.
- Integration tests (pytest marker `integration`): `tests/integration/pipeline_integration.py`.  
  Evidence: `tests/integration/pipeline_integration.py:17`, `pytest.ini:1-3`.

---

## B) Runtime Flows

## B.1 `/ask` flow (end-to-end)

### Call chain (exact)

1. FastAPI route receives request and creates `TraceRecorder`.  
   Evidence: `brain/api.py:27-36`.
2. Route calls canonical orchestrator `run_pipeline(question, trace=trace)`.  
   Evidence: `brain/api.py:37`, import at `brain/api.py:15`.
3. Pipeline refreshes catalog snapshot and capability discovery (if not injected).  
   Evidence: `brain/pipeline.py:45-56`.
4. Pipeline performs LLM-first template selection via `select_template(...)`.  
   Evidence: `brain/pipeline.py:58-61`.
5. Pipeline compiles deterministic plan from selected template+params.  
   Evidence: `brain/pipeline.py:63-72`, `brain/planner.py:204-622`.
6. Pipeline executes deterministic primitives with reflect loop.  
   Evidence: `brain/pipeline.py:74-82`, `brain/executor.py:889-943`, `brain/reflect.py:36-142`.
7. Pipeline composes final answer fields from evidence/gaps.  
   Evidence: `brain/pipeline.py:84-86`, `brain/composer.py:67-238`.
8. Optional LLM rewrite only rewrites wording of claim.  
   Evidence: `brain/pipeline.py:86-93`, `brain/llm_selector.py:582-625`.
9. API returns structured JSON with claim, evidence, gaps, selection trace, timing, and condensed/full trace.  
   Evidence: `brain/api.py:61-100`, `brain/api.py:73-95`, `brain/api.py:84-94`.

### LLM-first vs fallback behavior

- Selector LLM path requires:
  - provider configured (`selector_provider()`), health check `ok`, valid JSON schema, confidence >= threshold (default `0.5`).  
    Evidence: `brain/llm_selector.py:420-507`.
- Fallback path triggers on provider disabled, unhealthy/slow health, invalid output, validation errors, or low confidence.  
  Evidence: `brain/llm_selector.py:517-579`.

### Timing instrumentation points

- Request-level stage timings are recorded with `TraceRecorder.span(...)` and returned as `timing_ms`.  
  Evidence: `brain/trace.py:33-60`, `brain/pipeline.py:46-47`, `brain/pipeline.py:53-54`, `brain/pipeline.py:63-65`, `brain/pipeline.py:74-75`, `brain/pipeline.py:84-85`, `brain/api.py:43-44`.
- Executor records per-step spans: `executor_<step_type>`, plus nested kube spans (`k8s_list_get`, `k8s_events`, `k8s_logs`).  
  Evidence: `brain/executor.py:797-805`, `brain/executor.py:141-149`, `brain/executor.py:457-462`, `brain/executor.py:524-530`.

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI /ask
    participant P as pipeline.run
    participant S as llm_selector.select_template
    participant T as planner.compile_template
    participant E as executor.execute_from_plan
    participant R as reflect.reflect_round
    participant C as composer.compose_answer
    participant L as optional rewrite LLM

    U->>API: POST /ask {q}
    API->>P: run(question, trace)
    P->>P: catalog_refresh + k8s_discovery
    P->>S: select_template(question,...)
    alt LLM healthy + valid + confident
        S-->>P: selection(mode=llm, template_id, params)
    else unhealthy/timeout/invalid/low confidence
        S-->>P: selection(mode=fallback, llm_error)
    end
    P->>T: compile_template(template_id, params)
    T-->>P: deterministic Plan(steps)
    P->>E: execute_from_plan(plan)
    loop rounds <= max_rounds
        E->>E: execute_plan(primitives)
        E->>R: reflect_round(objective,bundle)
        R-->>E: satisfied? blocked? next steps?
    end
    E-->>P: ObjectiveExecutionResult
    P->>C: compose_answer(objective, execution)
    opt rewrite provider configured+healthy
      P->>L: maybe_rewrite_answer(claim)
      L-->>P: rewritten claim
    end
    P-->>API: final payload + trace + timing
    API-->>U: JSON response
```

---

## B.2 Ingestion flow (end-to-end)

### What exists in code today

- **Canonical runtime (`/ask`) does not call ingest/Qdrant code.**  
  Evidence: no qdrant/vector references in canonical path files (`brain/pipeline.py`, `brain/api.py`, `brain/planner.py`, `brain/executor.py`, `brain/composer.py`, `brain/llm_selector.py`).
- Ingestion/Qdrant code exists under `brain/_legacy/ingest.py` and `brain/_legacy/qdrant_store.py`.  
  Evidence: `brain/_legacy/ingest.py:355-387`, `brain/_legacy/qdrant_store.py:11-51`.

### Legacy ingest call chain

1. `ingest_once()` builds Qdrant client and ensures collection.  
   Evidence: `brain/_legacy/ingest.py:355-358`.
2. `collect_documents(state)` fetches many K8s resource types and builds text docs + vectors.  
   Evidence: `brain/_legacy/ingest.py:336-352`, `_build_doc` at `brain/_legacy/ingest.py:22-34`.
3. Upsert docs into Qdrant collection.  
   Evidence: `brain/_legacy/ingest.py:359-363`, `brain/_legacy/qdrant_store.py:26-40`.
4. Optional watch mode loops every `INGEST_INTERVAL`.  
   Evidence: `brain/_legacy/ingest.py:368-372`.

### Qdrant write path details (legacy)

- Collection created with cosine vectors of size `VECTOR_SIZE` (384).  
  Evidence: `brain/_legacy/qdrant_store.py:22`, `brain/_legacy/embedding.py:14`.
- Point ID is deterministic UUIDv5 of `doc_id` (dedupe-like upsert semantics by stable id).  
  Evidence: `brain/_legacy/qdrant_store.py:29-37`.
- Payload stored excludes `doc_id` and `vector`; includes other fields from document dict.  
  Evidence: `brain/_legacy/qdrant_store.py:35`.

### Operational note

- `scripts/setup.sh` calls `make ingest-once`, but current `Makefile` has no `ingest-once` target.  
  Evidence: `scripts/setup.sh:53`, `Makefile:9-85`.
- This indicates ingestion wiring is stale/inconsistent in current repo state.

```mermaid
flowchart TD
    A[legacy ingest main] --> B[ingest_once]
    B --> C[get_client(Qdrant)]
    B --> D[ensure_collection]
    B --> E[collect_documents(state)]
    E --> E1[Pods + logs]
    E --> E2[Deploy/DS/SS/Jobs/CronJobs]
    E --> E3[Services/Ingress/ConfigMaps/Events]
    E --> E4[Nodes/PV/PVC]
    E --> F[_build_doc + hash_embed]
    F --> G[upsert_documents]
    G --> H[Qdrant collection]

    style A fill:#f7f7f7,stroke:#666
    style H fill:#f7f7f7,stroke:#666
```

---

## B.3 `/capabilities` flow

### Flow

1. Route constructs `K8sClient` and `ClusterCapabilityModel.from_k8s(...)`.  
   Evidence: `brain/api.py:151-154`, `brain/capability_model.py:80-113`.
2. Route builds snapshot via `build_capabilities_snapshot(...)`.  
   Evidence: `brain/api.py:154`, `brain/capabilities_report.py:197-213`.
3. Snapshot includes:
   - `discovery_summary`
   - `llm_status`
   - `coverage_report`
   - `prerequisites`
   Evidence: `brain/capabilities_report.py:204-213`.

### Discovery, CRD mapping, and coverage checks

- API resources discovered across `/api` and `/apis`; stores group/version/kind/plural/namespaced/verbs.  
  Evidence: `brain/k8s_client.py:288-359`.
- CRDs fetched from `ApiextensionsV1Api`.  
  Evidence: `brain/k8s_client.py:360-384`.
- Coverage report tests bounded `list_any(..., limit=1)` for each listable resource and classifies OK/RBAC/error.  
  Evidence: `brain/capabilities_report.py:27-66`.

### Prerequisite checks

- Metrics API availability (`metrics.k8s.io` in discovered resources).  
  Evidence: `brain/capabilities_report.py:116-122`.
- Events access, logs access probe, node access.  
  Evidence: `brain/capabilities_report.py:123-162`.
- Optional observability heuristic (service names containing prometheus/grafana).  
  Evidence: `brain/capabilities_report.py:163-178`.
- If RBAC denied for diagnostics, includes a **proposed patch** RBAC YAML string.  
  Evidence: `brain/capabilities_report.py:80-105`, `brain/capabilities_report.py:188-189`.

### JSON shape returned by `/capabilities`

- Route response: `{ "error": null, ...snapshot }` on success.  
  Evidence: `brain/api.py:149-156`.
- Snapshot structure keys and sub-keys:
  - `discovery_summary.cluster_context`, `.api_resources`, `.crds`
  - `llm_status.template_selector` / `llm_status.explainer`
  - `coverage_report.total_resources`, `listable_total`, `listable_ok`, `listable_rbac_denied`, `listable_errors`, `top_denied_resources`, `top_error_resources`, `queryable_primitives`, `queryable_coverage_ratio`
  - `prerequisites.findings[]`, `prerequisites.recommendations[]`
  Evidence: `brain/capabilities_report.py:67-77`, `brain/capabilities_report.py:191-213`, `brain/llm_selector.py:628-658`.

---

## C) Template System (specific)

## C.1 Where templates are defined and registered

- Definitions: `brain/templates/templates.json`.  
  Evidence: `brain/templates/templates.json:1-238`.
- Registry loader/validator: `brain/templates/registry.py`.  
  Evidence: `brain/templates/registry.py:29-143`.
- Planner compiler consuming template id/params: `brain/planner.py:204-622`.

## C.2 Template list and behavior

Below includes intent/lane mapping, required params, primitives, typical question types, and failure modes.

- `EXISTS_RESOURCE`
  - Lane/operation: `EXISTS`.  
    Evidence: `brain/planner.py:86-90`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:10-13`.
  - Compile primitives: `CAP_CHECK` + `GET` (if named) else `LIST`; optional `RESOLVE` pre-step when named namespace missing.  
    Evidence: `brain/planner.py:247-303`, `brain/planner.py:276-292`.
  - Typical question: “do we have ingress”.
  - Failure modes: unsupported kind (stops after CAP_CHECK), 404/non-existence, RBAC denied.

- `COUNT_RESOURCE`
  - Lane: `COUNT`.  
    Evidence: `brain/planner.py:87-90`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:30-33`.
  - Compile primitives: `CAP_CHECK` + `LIST`; for `Pod groupby=namespace` adds namespace list step.  
    Evidence: `brain/planner.py:320-349`.
  - Typical: “how many namespaces”, “pods by namespace”.
  - Failure modes: if kind unsupported; if question implies relation (namespaces without pods), semantics depend on composer logic.

- `LIST_RESOURCE`
  - Lane: `LIST`.  
    Evidence: `brain/planner.py:88-90`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:51-54`.
  - Compile primitives: `CAP_CHECK` + `LIST` (+ `AGGREGATE` when `extras.include_count`).  
    Evidence: `brain/planner.py:350-375`.
  - Typical: “list all namespaces”.
  - Failure modes: may answer broad list when user asked filtered/derived list not explicitly modeled.

- `DESCRIBE_RESOURCE`
  - Lane: `DESCRIBE`.  
    Evidence: `brain/planner.py:90`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:72-75`.
  - Compile primitives: named -> `GET` + `RELATED`; unnamed -> `LIST`.  
    Evidence: `brain/planner.py:376-403`.
  - Typical: “describe pod X”, “status of deployments”.
  - Failure modes: if selected for yes/no questions, claim can become generic/insufficient.

- `POD_DIAGNOSE`
  - Lane: `DIAGNOSE`.  
    Evidence: `brain/planner.py:91-93`.
  - Required params: none (kind may be optional).  
    Evidence: `brain/templates/templates.json:90-98`.
  - Compile primitives: named -> `GET`, `EVENTS`, `LOGS`, `OWNER_CHAIN`, `RELATED`; unnamed -> list/events summary.  
    Evidence: `brain/planner.py:404-456`.
  - Typical: “why pod X crashing”.
  - Failure modes: missing namespace/name ambiguity, logs RBAC denied, pod not found.

- `DIAGNOSE_WORKLOAD`
  - Lane: `DIAGNOSE`.  
    Evidence: `brain/planner.py:92-93`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:109-113`.
  - Compile primitives: `GET`/`EVENTS`/`OWNER_CHAIN`/`RELATED` (named) else list/events.  
    Evidence: `brain/planner.py:458-504`.

- `SERVICE_DIAGNOSE_LB_PENDING`
  - Lane: `DIAGNOSE`.  
    Evidence: `brain/planner.py:93`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:128-132`.
  - Compile primitives: service `GET` + `EVENTS` + `RELATED` (or list/events).  
    Evidence: `brain/planner.py:506-546`.

- `DEPLOYMENT_ROLLOUT_STATUS`
  - Lane: `DESCRIBE`.  
    Evidence: `brain/planner.py:94`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:146-150`.
  - Compile primitives: deployment `GET` + `EVENTS` + `OWNER_CHAIN` (or list).  
    Evidence: `brain/planner.py:548-580`.

- `EVENT_SUMMARY`
  - Lane: mapped as `DESCRIBE`.  
    Evidence: `brain/planner.py:95`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:164-168`.
  - Compile primitives: `EVENTS`.  
    Evidence: `brain/planner.py:582-590`.

- `DIFF_RESOURCE`
  - Lane: `DIFF`.  
    Evidence: `brain/planner.py:96`.
  - Required params: `kind_ref`.  
    Evidence: `brain/templates/templates.json:183-186`.
  - Compile primitives: `DIFF` (uses live GET left/right specs).  
    Evidence: `brain/planner.py:592-604`, `brain/executor.py:628-652`.

- `RBAC_DENIED_HELP`
  - Lane: mapped to `HOWTO`.  
    Evidence: `brain/planner.py:97`.
  - Required params: none.  
    Evidence: `brain/templates/templates.json:201-205`.
  - Compile primitives: returns one `CAPABILITIES` step.  
    Evidence: `brain/planner.py:224-240`.

- `HOWTO_GENERIC`
  - Lane: `HOWTO`.  
    Evidence: `brain/planner.py:98`.
  - Required params: none.  
    Evidence: `brain/templates/templates.json:216-220`.
  - Compile primitives: `CAPABILITIES` only.  
    Evidence: `brain/planner.py:224-240`.

- `CAPABILITIES_REPORT`
  - Lane: `CAPABILITIES`.  
    Evidence: `brain/planner.py:99`.
  - Required params: none.  
    Evidence: `brain/templates/templates.json:231-235`.
  - Compile primitives: `CAPABILITIES` only.  
    Evidence: `brain/planner.py:224-240`.

## C.3 Selector behavior (providers, env, timeout, validation)

- Supported providers via abstraction: `openai`, `azure`, `bedrock`, `gemini`, `ollama`, `none`.  
  Evidence: `brain/llm/providers/__init__.py:19-40`.
- Selector env controls are read from `Settings`.  
  Evidence: `brain/config.py:26-50`, `brain/config.py:70`.
- LLM output is constrained by strict schema (`_selection_schema`) and validated by pydantic + template-param schema checks.  
  Evidence: `brain/llm_selector.py:84-121`, `brain/llm_selector.py:398-405`, `brain/llm_selector.py:487-503`.
- Invalid output / low confidence / provider issues route to fallback with `selection.llm_error` populated.  
  Evidence: `brain/llm_selector.py:509-525`, `brain/llm_selector.py:564-579`.
- Timeout behavior:
  - health timeout from config (`llm_selector_health_timeout_seconds`), bounded `0.2..8`.  
    Evidence: `brain/llm_selector.py:421`.
  - selector call timeout = min(selector timeout, budget seconds).  
    Evidence: `brain/llm_selector.py:462-468`.
  - health-gating uses `check_llm_health` with caching and latency budget hard-fail (`> 1.5 * budget`).  
    Evidence: `brain/llm/health.py:14-76`.
- Circuit behavior exists (open/close after repeated failures) and can skip LLM until cooldown expires.  
  Evidence: `brain/llm_selector.py:265-301`, `brain/llm_selector.py:431-442`.

---

## D) Executor primitives and capability coverage

## D.1 Primitive operations supported

Step enum / whitelist:
- `CAP_CHECK`, `RESOLVE`, `LIST`, `GET`, `EVENTS`, `LOGS`, `OWNER_CHAIN`, `RELATED`, `AGGREGATE`, `SNAPSHOT`, `DIFF`, `CAPABILITIES`.  
  Evidence: `brain/planner.py:15-31`.

Implementation dispatch is in `_execute_step(...)`.  
Evidence: `brain/executor.py:270-764`.

## D.2 Primitive -> K8s API behavior

- `LIST`: uses `_list_kind` -> `k8s.list_any(...)` (or compatibility `list_kind`).  
  Evidence: `brain/executor.py:126-162`, `brain/executor.py:369-424`.
- `GET`: uses `_get_kind` -> `k8s.get_any(...)` with namespace resolution fallback for namespaced kinds.  
  Evidence: `brain/executor.py:164-208`, `brain/executor.py:425-447`.
- `EVENTS`: by object UID (`get_events_for_uid`) or all events list.  
  Evidence: `brain/executor.py:449-493`, `brain/k8s_client.py:427-430`.
- `LOGS`: pod-only, tries cross-namespace name find if namespace absent, then `get_pod_logs_tail`.  
  Evidence: `brain/executor.py:494-545`, `brain/k8s_client.py:432-433`.
- `OWNER_CHAIN`: follows ownerReferences recursively with `GET`.  
  Evidence: `brain/executor.py:547-582`.
- `RELATED`: pod->service selector relation lookup or generic marker evidence.  
  Evidence: `brain/executor.py:583-626`.
- `DIFF`: fetch left/right objects and compare serialized `spec`.  
  Evidence: `brain/executor.py:628-652`.
- `AGGREGATE`: namespace/pod-phase rollups.  
  Evidence: `brain/executor.py:677-707`, helper funcs `brain/executor.py:238-257`.
- `CAPABILITIES`: invokes `build_capabilities_snapshot`.  
  Evidence: `brain/executor.py:654-675`, `brain/capabilities_report.py:197-213`.

## D.3 Namespaced vs cluster-scoped handling

- Discovery metadata includes `namespaced` and verbs for each resource.  
  Evidence: `brain/k8s_client.py:288-359`.
- Planner chooses `namespace='*'` for cluster scope when unspecified.  
  Evidence: `_scope_namespace` in `brain/planner.py:189-201`.
- GET on namespaced resources requires namespace in `k8s_client.get_any`, else raises error.  
  Evidence: `brain/k8s_client.py:271-273`.
- Resolver handles namespaced/cluster-scoped differently and cross-namespace search when needed.  
  Evidence: `brain/resolver.py:67-97`, `brain/resolver.py:128-184`.

## D.4 Error shaping and gaps

- Kubernetes `ApiException` is normalized into concise text (`status/reason/message/kind/name/namespace`), with full body/headers only in debug mode.  
  Evidence: `brain/errors.py:23-53`, `brain/errors.py:56-78`.
- Executor maps 404 -> `NOT_FOUND` or `LOGS_UNAVAILABLE`; 403 -> `RBAC_DENIED` and blocking.  
  Evidence: `brain/executor.py:719-748`, blocking codes at `brain/executor.py:81`, `brain/executor.py:760-764`.
- Final answer always surfaces missing context from gaps and non-existence evidence where applicable.  
  Evidence: `brain/composer.py:78-89`, `brain/composer.py:230-238`.

## D.5 Brittle heuristics still present

- Regex-heavy objective detection and name extraction.  
  Evidence: `brain/objective.py:64-164`.
- Fallback relation heuristics for “namespaces without pods” via regex.  
  Evidence: `brain/llm_selector.py:319-337`.
- LLM selection output normalization/repair may infer missing template/kind using deterministic parser.  
  Evidence: `brain/llm_selector.py:212-242`.
- Output contract exists on Objective but appears not enforced downstream.  
  Evidence: fields defined in `brain/objective.py:24-30`; only set in objective creation `brain/objective.py:276-280` and `brain/planner.py:163-166`; no execution/composition checks found by search.

---

## E) Semantic Search Reality Check

## E.1 Is Qdrant/embedding used in live pipeline?

### Finding

- **No**, not in canonical `/ask` runtime path.

### Evidence

- Canonical path files contain no qdrant/vector/embedding references: `brain/pipeline.py`, `brain/api.py`, `brain/llm_selector.py`, `brain/planner.py`, `brain/executor.py`, `brain/composer.py`.  
  Evidence: grep output for these files shows no qdrant/vector hits.
- Qdrant/vector code exists only in `brain/_legacy/*` and config fields.  
  Evidence: `brain/_legacy/qdrant_store.py`, `brain/_legacy/embedding.py`, `brain/_legacy/ingest.py`, and `brain/config.py:14-21`.

## E.2 Document schema stored in Qdrant today

### Legacy schema (only)

- Built doc fields: `doc_id`, `kind`, `namespace`, `name`, `ts`, `text`, `tags`, plus `vector`.  
  Evidence: `brain/_legacy/ingest.py:22-34`.
- Upsert payload excludes `doc_id` and `vector`; these are not stored as payload fields.  
  Evidence: `brain/_legacy/qdrant_store.py:35`.
- Deterministic point ID: UUIDv5(doc_id) -> upsert dedupe by stable id.  
  Evidence: `brain/_legacy/qdrant_store.py:29-34`.
- Search functions available in legacy store: plain vector search and exact field filter search.  
  Evidence: `brain/_legacy/qdrant_store.py:43-51`.

### Dedupe/fingerprint/diff/time-window

- Dedupe behavior: stable point IDs from `doc_id` (yes).  
- Fingerprint field: **none explicit** in payload.
- Diff docs: ConfigMap changes emit `ConfigMapChange` docs in legacy ingest.  
  Evidence: `brain/_legacy/ingest.py:241-261`.
- Time-window retrieval logic in canonical runtime: **not supported**.
- Legacy search has generic field filter helper but no integrated pipeline use.  
  Evidence: `brain/_legacy/qdrant_store.py:47-51`.

## E.3 What semantic questions are truly supported today?

- “similar incidents” -> **not supported in canonical runtime**.  
  Reason: no vector retrieval in `pipeline/api/executor/composer` path.
- “what changed” -> **partially supported deterministically** only as explicit two-object spec diff (`DIFF_RESOURCE`), not semantic/time-series memory.  
  Evidence: `brain/planner.py:592-604`, `brain/executor.py:628-652`.
- “where did config come from” -> **not supported as semantic provenance query** in canonical flow.
- “summarize evidence across time” -> **not supported** in canonical flow; evidence is per request execution and current cluster state.

Conclusion: semantic memory/search is currently legacy-only and not active in production path.

---

## F) Observed Issues from Recent Outputs (mapped to code)

## F.1 “do we have any secrets?” -> DESCRIBE + insufficient evidence

Likely causes in current code:

1. LLM selector can choose `DESCRIBE_RESOURCE`; system accepts it if confidence >= threshold, without intent correction for yes/no phrasing.  
   Evidence: acceptance logic `brain/llm_selector.py:504-507`; no post-check against question intent.
2. If DESCRIBE selected and no name provided, planner runs LIST summary path (`DESCRIBE_RESOURCE` unnamed branch), and composer may produce generic summarize/insufficient output depending evidence.  
   Evidence: `brain/planner.py:394-402`, `brain/composer.py:141-152`.
3. Deterministic fallback itself would normally map “do we have …” to `EXISTS` (objective regex includes `do we have` and `do we any`).  
   Evidence: `brain/objective.py:82-94`.

So this mismatch is likely selector misclassification, not fallback parser behavior.

## F.2 “do we have any namespace that does not have pods?” -> fallback wrong semantics

- Fallback has a special regex route to `COUNT_RESOURCE(kind=Pod, groupby=namespace)`.  
  Evidence: `brain/llm_selector.py:319-337`.
- Composer tries to convert pod-by-namespace counts into “namespaces without pods” by comparing with namespace inventory (`namespace_list` evidence).  
  Evidence: `brain/composer.py:105-127`.
- If namespace inventory evidence is missing or template mis-selected, answer can degrade.  
  Evidence: composer explicitly emits missing-context path at `brain/composer.py:126-127`.

## F.3 “why kube-scheduler restarted 3 times” -> NotFound / namespace mismatch

Current behavior drivers:

- Namespace extraction requires explicit namespace phrases only; otherwise namespace is `None`.  
  Evidence: `brain/objective.py:110-138`.
- Planner inserts `RESOLVE` when name exists and namespace missing for namespaced kind.  
  Evidence: `brain/planner.py:276-292`.
- Resolver then cross-searches all namespaces by name.  
  Evidence: `brain/resolver.py:128-170`.
- Subsequent GET/EVENTS/LOGS steps are rebound to resolved namespace.  
  Evidence: `brain/executor.py:791-818`.

Therefore, in current code, pure namespace mismatch should often be mitigated. Remaining NotFound cases can still happen when:
- extracted `name` is partial/wrong (`objective` regex), or
- selected template/kind is wrong (LLM misclassification), or
- resource genuinely absent.

## F.4 LLM selector timeouts vs fallback selection

- Selector does health check first (`selector_health`) and LLM call with bounded timeout (`selector_llm`), then falls back on any failure/low confidence.  
  Evidence: `brain/llm_selector.py:444-525`.
- Health cache and budget hard-fail logic can force fallback quickly on repeated slow calls.  
  Evidence: `brain/llm/health.py:25-35`, `brain/llm/health.py:61-65`.
- Circuit breaker can skip LLM while open, forcing fallback with explicit error message.  
  Evidence: `brain/llm_selector.py:431-442`, `brain/llm_selector.py:265-301`.

---

## G) Config and Env

## G.1 Env vars read by runtime code

From `brain/config.py` and direct `os.getenv` reads:

- Core:
  - `NAMESPACE` (`demo-aiops`)  
  - `QDRANT_URL` (`http://localhost:6333`)  
  - `QDRANT_COLLECTION` (`docs`)  
  - `BRAIN_STATE_FILE` (`.brain_state.json`)  
  - `INGEST_INTERVAL` (`10`)  
  - `BRAIN_PORT` (`7007`)  
  - `TOP_K` (`6`)  
  - `EMBEDDING_ENDPOINT` (`http://embed:8080`)  
  - `EMBEDDING_MODEL` (`intfloat/e5-small-v2`)  
  - `LLM_ENDPOINT` (`http://llm:11434`)  
  - `LLM_MODEL` (`tinyllama`)  
  Evidence: `brain/config.py:13-23`.

- Selector LLM:
  - `LLM_SELECTOR_PROVIDER`, `LLM_SELECTOR_ENDPOINT`, `TEMPLATE_LLM_ENDPOINT` (alias)
  - `LLM_SELECTOR_MODEL`
  - `LLM_SELECTOR_API_KEY` (fallbacks: `OPENAI_API_KEY`, `AZURE_OPENAI_API_KEY`)
  - `LLM_SELECTOR_API_VERSION` (fallback `AZURE_OPENAI_API_VERSION`)
  - `LLM_SELECTOR_REGION` (fallback `AWS_REGION`/`AWS_DEFAULT_REGION`)
  - `LLM_SELECTOR_TIMEOUT_S` (fallback `TEMPLATE_LLM_TIMEOUT_SECONDS`)
  - `LLM_SELECTOR_CIRCUIT_FAILURES`
  - `LLM_SELECTOR_CIRCUIT_COOLDOWN_S`
  - `LLM_SELECTOR_HEALTH_TIMEOUT_S`
  Evidence: `brain/config.py:26-50`.

- Rewrite LLM:
  - `LLM_REWRITE_PROVIDER`, `LLM_REWRITE_ENDPOINT`, `EXPLAINER_LLM_ENDPOINT` (alias)
  - `LLM_REWRITE_MODEL`
  - `LLM_REWRITE_API_KEY` (fallbacks: `OPENAI_API_KEY`, `AZURE_OPENAI_API_KEY`)
  - `LLM_REWRITE_API_VERSION` (fallback `AZURE_OPENAI_API_VERSION`)
  - `LLM_REWRITE_REGION` (fallback `AWS_REGION`/`AWS_DEFAULT_REGION`)
  - `LLM_REWRITE_TIMEOUT_S` (fallback `EXPLAINER_LLM_TIMEOUT_SECONDS`)
  - `LLM_REWRITE_HEALTH_TIMEOUT_S`
  Evidence: `brain/config.py:53-68`.

- Shared:
  - `LLM_BUDGET_MS`
  - `BRAIN_RUN_ID`
  - `STALE_VECTOR_SECONDS`
  Evidence: `brain/config.py:70-72`.

- Other runtime env reads:
  - `BRAIN_DEBUG` (error verbosity) - `brain/errors.py:35`
  - `ASK_TIMEOUT` (CLI default timeout) - `brain/ask_cli.py:49`
  - `SELF_TEST_TIMEOUT`, `BRAIN_PORT` in latency self-test - `brain/self_test_latency.py:55-61`
  - Bedrock region fallback from `AWS_REGION`/`AWS_DEFAULT_REGION` - `brain/llm/providers/bedrock_provider.py:22`

## G.2 `.env` vs `.envrc` expectations

- Code does **not** load `.env` automatically; it reads process environment via `os.getenv`.  
  Evidence: direct env reads in `brain/config.py` and others.
- `.envrc` is shell tooling (`direnv`) behavior, not Python behavior. If `.envrc` is not loaded into current shell/session, values are not applied.

## G.3 Makefile behavior

- `make brain` runs uvicorn; `make ask` runs CLI; both use shell environment present at invocation time.  
  Evidence: `Makefile:65-70`.
- `make test` explicitly sets `BRAIN_TEST_MODE=1`.  
  Evidence: `Makefile:81-83`.

---

## H) Testing

## H.1 Current tests and coverage

- `tests/test_pipeline.py`
  - LLM-first selection when configured.
  - Fallback when LLM missing.
  - “namespace=we” regression guard.
  - secret redaction policy.
  - count+names fallback behavior.
  - capabilities snapshot includes llm_status.
  - node memory gap messaging.
  Evidence: `tests/test_pipeline.py:149-299`.

- `tests/test_selector_templates.py`
  - selector schema validation fallback.
  - health gate skip behavior.
  - template compile step whitelist.
  - end-to-end selection mode switching.
  - namespace-without-pods fallback handling.
  Evidence: `tests/test_selector_templates.py:127-242`.

- `tests/test_answer.py`
  - objective extraction, plan behavior on unsupported/empty resources.
  - playbook classification.
  - reflect loop satisfied/blocked.
  - legacy `AnswerEngine` delegation to pipeline.
  Evidence: `tests/test_answer.py:125-253`.

- `tests/integration/pipeline_integration.py`
  - kind cluster setup + manifests.
  - EXISTS/COUNT/DIAGNOSE/KIND_NOT_PRESENT and RBAC denied logs behavior.
  Evidence: `tests/integration/pipeline_integration.py:192-255`.

- `tests/legacy/ingest_legacy.py`
  - legacy ingest components under stubs.
  - file name is not `test_*.py`, so default unittest discovery typically does not include it unless explicitly targeted.
  Evidence: `tests/legacy/ingest_legacy.py:1-67`.

## H.2 Minimal golden tests to prove core behavior

Already present and useful:

1. LLM selection + fallback correctness: `tests/test_selector_templates.py:127-175`.
2. Template compile whitelist + deterministic execution path: `tests/test_selector_templates.py:176-188`.
3. Pipeline LLM-first order and fallback regressions: `tests/test_pipeline.py:149-214`.
4. Executor + reflect + diagnose behavior: `tests/test_answer.py:161-219`.
5. Real-cluster integration for evidence correctness: `tests/integration/pipeline_integration.py:207-255`.

## H.3 Semantic search tests

- **No canonical semantic-search tests found** (because canonical runtime does not currently use vector/Qdrant retrieval).
- Only legacy ingest test coverage exists under `tests/legacy/ingest_legacy.py`.

---

## I) What’s Missing to Make Semantic Search the Hero? (Checklist only)

Based on current code state:

- [ ] Integrate vector retrieval into canonical pipeline path (`brain/pipeline.py`) with clear template gating (currently absent).
- [ ] Define canonical evidence document schema (not legacy-only) with stable ids, source links, namespace/kind/name/time fields.
- [ ] Add time-window indexing and query filters (currently no canonical time-based retrieval).
- [ ] Add diff tracking over time (current `DIFF_RESOURCE` compares two live objects only, not temporal snapshots).
- [ ] Add “similar incident” retrieval template and deterministic post-filtering over retrieved docs.
- [ ] Add provenance tracing (“where config came from”) by linking owner/refs + historical docs.
- [ ] Add memory/semantic regression tests in canonical suite (none currently).
- [ ] Align stale docs/scripts with real runtime (`scripts/setup.sh` vs missing `ingest-once` target).
- [ ] Expose retrieval stats in `/debug/latency` and `/capabilities` once semantic path is integrated.

---

## Evidence Notes

- All claims above are derived from direct code inspection with line references.
- Where behavior appeared historical/inconsistent with current code (example outputs from older runs), this report labels likely causes and distinguishes current implementation paths.

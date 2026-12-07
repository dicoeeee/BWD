# BWD API, Eval Service & KB Dual-Toolbox Contracts (`contracts/api.md`)

> FastAPI implements these HTTP endpoints and exports `contracts/api/openapi.json` via `make openapi`, which generates `web/src/api/schema.d.ts`. All error responses follow `{ "code": str, "message": str, "detail": dict, "request_id": str }`.
>
> **Minimal Identity Guard (No RBAC Bloat)**:
> - KB and audit reads (`/api/v1/kb/*`, `/api/v1/audit/tasks*`) enforce `AuthIdentityPort` trusted `allowed_products` & `allowed_projects` scoping. Phase 1 evaluation reads follow the shared dataset policy in §4.
> - All governance write actions (proposal review, fake-fix waiver/confirm, pattern ignore/merge, audit-sample grading, release execute/manual-confirm/rollback, Wiki batch approval) require `TrustedCallerIdentity.is_bwd_reviewer == True` (`403 Forbidden` otherwise).

---

## 1. System, Health & Mock-Only Demo Controls
- `GET /healthz` → `200 { "status": "ok" }`
- `GET /readyz` → **`200`** `{ "status": "ready", ... }` when PG, Redis, and MinIO/S3 are healthy; **`503`** `{ "status": "degraded", "pg": bool, "redis": bool, "storage": bool, "adapter_modes": { ... } }` when any dependency is unreachable (wired via `bwd.apps.bootstrap`).
- **Mock-Only Demo Controls** (**registered ONLY when `BWD_ADAPTER_MODE=mock`; MUST return `404` when `enterprise`**):
  - `GET /api/v1/dev/mock-faults` / `POST /api/v1/dev/mock-faults` — Inspect or switch live mock behavior for demos (e.g., `platform_a_mode: normal | timeout_but_activated | timeout_and_old_not_in_flight | timeout_and_query_fails | timeout_and_third_version`, `eval_fast_demo_mode: bool` completing submitted batches in 1–2s).

---

## 2. Collector & Audit (`/api/v1/collector`, `/api/v1/audit`)
- `POST /api/v1/collector/sync/ba` — Trigger cursor-based T+0 pull from `BaPlatformPort` (persisting cursor in `sync_cursors` only after full page commit; also scheduled via Celery beat).
- `POST /api/v1/collector/sync/mr-backfill` — Trigger per-repo T+3~7+ MR lifecycle fetch + human net Diff computation via `CodeHostMrPort` (idempotent update of original task; also scheduled via Celery beat).
- `GET /api/v1/audit/tasks` — Scoped paginated list (`product_id`, `release_id`, `case_source_type`, `outer_final_status`, `signal_tag`, `primary_category`, `date_from`, `date_to`).
- `GET /api/v1/audit/tasks/{healing_task_id}` — Scoped full 4-layer view (`task`, `rounds[]`, `attempts[]`, `classifications[]`, `mr_backfill`, `attribution_card`, S3 artifact preview).

---

## 3. Knowledge Base HTTP + Remote Dual Toolbox CLI/MCP (`/api/v1/kb`)

### 3.1 Agent Dual Toolbox HTTP Endpoints (Enforces 5 Read Filters + Shared Per-Failure-Object Budget)
> **Scope Note**: This web/API repository implements and exports the **6 HTTP endpoints** below (`POST /api/v1/kb/tools/*`) via `contracts/api/openapi.json` with machine-readable structured errors (`{code, message, detail, request_id}`). The standalone `bwd kb` CLI binary & MCP wrapper (including client-side 3s per-call timeout & fail-stop behavior) are deferred to a separate client repository (e.g., Go/Rust single binary); the left column preserves the logical tool-name mapping for that client.

The **5 BWD tool endpoints** (`ls`, `grep`, BWD `read`, `search`, `graph`) enforce the **5 Mandatory Read Filters** (`snapshot_id`, `repo_id IN (shared, trusted_product)`, trusted `access_scope` narrow-only, `ai_access=true`, `status IN ('published', 'needs_review')`), **return the resolved `snapshot_id`**, and parse `node_ref` by splitting on the **first `:` only** (reserved prefixes: `pat`, `vocab`, `shared`). **Wiki fallback calls** (`wiki_search` and Wiki-mode `read`) enforce the caller's trusted `allowed_products` scope **without requiring an active BWD snapshot**, and log `case_source_id="corp-wiki", snapshot_id=NULL`. BWD and Wiki fallback calls share one **per-`(run_id, failure_object_key)` budget** (≤ 3 searches incl. pagination, ≤ 3 full doc reads across BWD & Wiki combined, ≤ 60s deadline from `budget_started_at`):

| Tool (CLI / MCP) | HTTP Endpoint | Key Behavior & Accounting |
|---|---|---|
| `bwd kb ls` / `kb_ls` | `POST /api/v1/kb/tools/ls` | Directory listing (1 level + title + summary) + resolved `snapshot_id`; logged as browse, NOT case hit |
| `bwd kb grep` / `kb_grep` | `POST /api/v1/kb/tools/grep` | Matched line + 1 line before/after ONLY (no full body), max 1,500 tokens + resolved `snapshot_id`; **counts (incl. pagination) toward shared 3-search cap**; if body-heavy, also counts toward 3-doc cap |
| `bwd kb read` / `kb_read` | `POST /api/v1/kb/tools/read` | Full document read by **either** BWD `node_ref` (5 read filters + filtered 1-hop inline pitfalls/conflicts incl. declaring file permission check, `case_source_id="bwd-kb"`, resolved `snapshot_id`, `version(blob_sha)`, `source_url`, `read_at`) **or** Wiki `wiki_page_id` (proxies `CorpWikiPort.get_page` within trusted product scope, no active BWD snapshot required, `case_source_id="corp-wiki"`, `snapshot_id=NULL`, `version(revision)`, `source_url`, `read_at`); **both count toward the shared 3-doc cap** |
| `bwd kb search` / `kb_search` | `POST /api/v1/kb/tools/search` | 4-way recall (`BAAI/bge-small-zh-v1.5` 512d) + local in-process Cross-Encoder rerank (**`BAAI/bge-reranker-base`**) + 1–2 hop graph expansion (3-point edge check incl. declaring file filter!) + resolved `snapshot_id`; **counts toward 3-search cap** |
| `bwd kb graph` / `kb_neighbors` | `POST /api/v1/kb/tools/graph` | 1–2 hop `{nodes, edges}` (closed 8 edge types, full `node_ref` IDs) + resolved `snapshot_id` + 3-point edge check (declaring file + source + destination/Pattern Anchor) + `apps/api` title enrichment via `workbench.facade`; logged as browse |
| `bwd kb wiki-search` / `kb_wiki_search` | `POST /api/v1/kb/tools/wiki_search` | BWD-proxied Wiki fallback (`CorpWikiPort.search_fallback`) scoped to trusted `allowed_products` (works even without an active BWD snapshot); shares the exact same per-`(run_id, failure_object_key)` 3-search / 3-doc / 60s budget (`case_source_id="corp-wiki"`, `snapshot_id=NULL`) |

### 3.2 Human Web KB Search & Management Endpoints
- `POST /api/v1/kb/search` — **Human Web Search (Menu ②)**: zero agent 3-search budget limit; enforces `snapshot_id` + `repo_id` + trusted `access_scope`, while allowing reviewers (`is_bwd_reviewer=True`) to filter `status` (including `draft`, `deprecated`) and `ai_access` (`true`/`false`) for lifecycle management. *(Phase 1 keeps `TrustedCallerIdentity` minimal; blocking agent runtime credentials from this endpoint is enforced at the enterprise SSO/API gateway in E1.)*
- `GET /api/v1/kb/snapshots` / `POST /api/v1/kb/snapshots/build` — List snapshots or trigger idempotent Git Indexer build (converging by `repo_commits_digest`, resetting a prior `failed` snapshot back to `building` on retry; never activates online snapshot directly — activation goes through `/api/v1/releases`).
- `GET /api/v1/kb/items/{repo_id}/{node_id}` / `PUT /api/v1/kb/items/{repo_id}/{node_id}` — Dual-view detail, optimistic-lock (`expected_blob_sha`) edit commit to candidate branch, emergency disable prep, or sanitized promotion PR (`POST /api/v1/kb/items/{repo_id}/{node_id}/promote`).
- `GET /api/v1/kb/items/{repo_id}/{node_id}/diff?from_sha=...&to_sha=...` — Historical Unified Git Diff between any two revisions.
- `POST /api/v1/kb/wiki-migrations/batches` / `GET /api/v1/kb/wiki-migrations/batches/{batch_id}` / `GET /api/v1/kb/wiki-migrations` / `POST /api/v1/kb/wiki-migrations/{migration_id}/decision` — Product-batched Wiki import (multi-batch history preserved via `(batch_id, wiki_page_id, target_repo_id, target_node_id)`), 3-column review using frozen `source_content_uri`, and sampling rejection threshold gate.

#### Tool requests and Wiki batch review (Ticket 07)

- Every tool request supplies a nonempty `run_id` and `failure_object_key`. BWD calls select a ready snapshot using explicit `snapshot_id`, then `BWD_SNAPSHOT_ID`, then the active release. Callers with multiple product grants select one `product` per agent tool call. Wiki calls require an authorized `product`. A BWD read specifies `node_ref`, a Wiki read specifies `wiki_page_id`. The generated schema defines both request variants.
- `grep` accepts `pattern`, optional `regex`, `dir`, `limit` and `offset`. Continue at the returned `next_offset` until it is null. The complete response is bounded conservatively in UTF-8 bytes. When snippets expose at least 512 bytes from one document, that document also consumes a read. A Wiki search returns a short excerpt per page.
- The service timestamps the first successful tool call for a failure object. Later calls share that start time and both quotas. A spent quota returns HTTP 429 (`KB_BUDGET_EXHAUSTED`, with the resource in `detail`). An expired deadline returns HTTP 408 (`KB_DEADLINE_EXCEEDED`). An unauthorized scope selector returns 403 (`FORBIDDEN`), and an unavailable document or snapshot returns 404 (`NOT_FOUND`).
- A reviewer posts `product`, `sample_size` and `reject_threshold` to `/wiki-migrations/batches`. HTTP 202 returns the durable batch ID. The Celery worker drafts the product's pages and publishes the complete batch for sampling. GET on the batch reports counters. GET on `/wiki-migrations?batch_id=…` returns the frozen source, draft, review state, sample membership and expected target SHA.
- Review a sampled row with `{"decision":"approve","expected_blob_sha":null}` for a new file, or its expected blob SHA for an existing target. Reject with `{"decision":"reject","expected_blob_sha":null}`. Both fields are required. For rejection, `expected_blob_sha` accepts null or a 40- or 64-character lowercase hexadecimal SHA. Only approval compares the value against the target. Once the sample is complete, the service compares its pass rate with the batch threshold. A passing batch applies approved drafts to the product candidate branch and opens remaining pages for individual review. A rejected batch retains its frozen history. A changed Git baseline returns 409. A page without a source revision requires a versioned re-import before approval.

#### Git management payloads and commit pinning

- A composite build accepts `{"repo_commits":{"bwd-kb-alpha":"<full commit SHA>"}}`. Explicit pins update the most recently confirmed ready combination under the build lock. Every build request validates the resolved Git commits against current admission rules before confirming them, including requests that match an existing ready snapshot. Successful reuse returns the same snapshot ID. Admission rejection returns HTTP 422 and preserves both the confirmed base and historical replay by ID. On the first build, missing repositories resolve from their registered main refs. An empty map resolves all registered main refs. Global builds require a reviewer with access to the registered repositories. The snapshot list exposes commit pins only for repositories readable by the caller.
- Item detail takes an optional `snapshot_id` and defaults to the active ready release. It returns frontmatter, original Markdown, blob SHA, repository path and the filtered one-hop graph. Optional `product` and `project` selectors narrow the trusted identity on reads.
- A candidate edit accepts `markdown`, `expected_blob_sha`, optional `snapshot_id` and an optional `candidate/...` branch (default `candidate/kb`). The validated base and file SHA are checked before updating the candidate ref. Conflicts return HTTP 409. Setting `deprecated` or `ai_access: false` prepares a candidate revision.
- Promotion accepts a sanitized public `markdown` draft and optional source `snapshot_id`. The server validates it against the shared main commit and opens a product-to-shared PR. Its head contains the shared base plus that single public file. Historical diff requires full commit SHAs and checks the caller's access to each existing version of the requested node.

---

## 4. Evaluation Service & Gate (`/api/v1/eval`)

Phase 1 shares evaluation reads internally across products. Under `/api/v1/eval/*`, sample lists, heatmaps, query previews, batch details and run results have no per-product read isolation. A `product_id` tag narrows sample selection. Governance writes, including sample creation or edits, reproduction verification, dataset freeze and run cancellation, require `TrustedCallerIdentity.is_bwd_reviewer` and return `403` for other callers.

- **API 1 (Backward-Compatible Single-Run Trigger)**: `POST /api/v1/eval/runs`
  - Legacy call `{ "legacy_eval_id": "..." }` (or `{ "eval_id": "..." }` alias) remains valid (`batch_run_id=NULL`, auto-generates `idempotency_key="legacy:<eval_id>:<uuid4>"`).
  - BWD batch call passes `{ batch_run_id, sample_id, sample_version, arm, repeat_idx, attempt_seq, idempotency_key, retry_of_uuid?, skill_download_config, expected_enterprise_bundle_sha256, bwd_snapshot_id, product_id }`; same key + same payload → `200` original `run_uuid`; same key + different payload → `409 Conflict`.
  - For a frozen batch, API 1 validates the member, arm, version, repeat index, product, Skill download config and digest, snapshot, model and deterministic attempt key against the manifest before calling the service. A mismatch returns `409`. A retry must also reference the effective infrastructure failure of that trial. An ID already used for independent runs cannot subsequently identify a new frozen batch.
  - To derive the frozen trial’s key, encode the ordered array `[batch_run_id, sample_id, sample_version, arm, repeat_idx, attempt_seq]` with Python-compatible `json.dumps(..., ensure_ascii=True, separators=(",", ":"))`, then take the lowercase SHA-256 hex digest of its UTF-8 bytes. The first attempt uses `attempt_seq=1`.
- **API 2 (Split Status Query + Host Verification Receipt + Cost Metrics)**: `GET /api/v1/eval/runs/{run_uuid}`
  - Returns `execution_status`, `eval_verdict`, `failure_class`, `actual_sample_version`, `actual_enterprise_bundle_sha256`, **`duration_sec`**, **`token_usage` (`input_tokens`, `output_tokens`, `cache_read_tokens`)**, `actual_case_sources`, `host_receipt_version`, `host_receipt` (`HostVerificationReceipt`), and `fake_fix_findings[]`.
  - `POST /api/v1/eval/runs/{run_uuid}/cancel` records a reviewer cancellation. Batch detail includes every attempt and identifies the highest non-canceled attempt for each trial.
- **API 3 (Multi-Tag Sample Query & Capacity Estimator)**: `POST /api/v1/eval/samples/query`
  - Accepts optional `is_standard_release` and `dataset_version`, sharing the exact MustPass + cross-scenario auto-merge and `(sample_id, sample_version)` `max(repeats)` deduplication rules with batch creation;
  - Explicitly returns `deduped_samples[]`, `dimension_distribution`, `paired_runs`, `total_executions` (`paired_runs * 2`), `estimated_container_hours`, `available_concurrency`, `estimated_p95_minutes`, and `p95_estimation_basis`.
  - A confirmed policy migration contributes one pair with the old baseline version’s average duration plus the frozen candidate version’s average duration. The average-based P95 estimate uses the larger of the longest individual arm and the summed execution minutes divided by concurrency, with a 20% allowance rounded up to whole minutes. Preview and batch creation use the same workload.
  - Selecting a production `must_fix` baseline requires a recorded successful check and input that satisfies the current reproduction rules for that exact historical version. A legacy timestamp alone cannot establish eligibility. Preview and submission return `409` if the service cannot attest to the baseline.
  - Rules are ORed, filters in a rule are ANDed, and arrays on scalar dimensions represent IN. For `custom_tags`, an array requires all supplied tags, while `{"in": ["smoke", "multi_module"]}` matches either tag.
- `GET /api/v1/eval/samples` / `GET /api/v1/eval/samples/heatmap` / `POST /api/v1/eval/samples/{sample_id}/verify-repro` / `PATCH /api/v1/eval/samples/{sample_id}` / `POST /api/v1/eval/datasets/freeze` — Routed through `EvalServicePort` (`legacy_eval` schema in local mock).
  - Reviewers can create a sample with `POST /api/v1/eval/samples`, patch selected fields, verify a specific version with `{"sample_version": 2}`, or freeze a release. A status-only patch to `excluded` or `suspect_defect` succeeds even if the stored input object is missing and preserves the sample version. New versions use the `regression` split and inherit any established production provenance. The management list accepts an optional `status` filter.
  - PATCH responses and sample lists report the effective production source, including an origin recovered from an earlier version. When freezing a new release, the service resolves that same origin for each selected member and checks production `must_fix` admission for its selected version. If any such member lacks valid reproduction evidence, the freeze returns `409` and creates no release.
  - Omitting `sample_ids` freezes every sample active at one instant during the request. The manifest and admission checks use the versions, production origins and verification records from that same snapshot.
- `GET /api/v1/eval/batches` / `POST /api/v1/eval/batches` / `GET /api/v1/eval/batches/{batch_run_id}` — List batches, persist frozen `eval_batch_manifests` **before** dispatching (**when `is_standard_release=True`, server automatically merges user tag rules + ALL active `is_must_pass=True` samples from `dataset_version` + cross-scenario slice before deduping**; non-migrated samples share the frozen dataset version on both arms, while policy-migrated samples explicitly declare confirmed `(baseline_sample_version, candidate_sample_version)` verified against existing versions & `dataset_version` as 1 pair; binds `dataset_manifest_sha256`, `optimization_goal`, and S8b receipt fields), dispatch runs via deterministic `idempotency_key`s (replayable on mid-batch restart/retry without re-executing completed trials), and compute paired gate report (deterministic multi-reason precedence **`BLOCK > INCONCLUSIVE > PENDING_REVIEW > PASS`**, preserving all simultaneous triggers in `gate_reasons[]`).
  - A repeated `batch_run_id` must match the original validated submission. The comparison preserves JSON value types, including nested Skill download settings, and ignores object key order. For example, changing `true` to `1` returns `409` before dispatch.
- `GET /api/v1/eval/findings` / `POST /api/v1/eval/findings/{finding_id}/review` — List findings (filterable by `batch_run_id`, `state`, `source_type`) and reviewer-only transition `rule_triggered` → `confirmed_violation` or scoped `false_positive_waived` (**atomically recomputing `gate_status` and `gate_reasons[]` for the owning `batch_run_id` when reviewing an `eval_run` finding**; re-scanning the same unique key preserves reviewed terminal states).

---

## 5. Evolution Workbench & Unified Release (`/api/v1/workbench`, `/api/v1/releases`)

- `GET /api/v1/workbench/overview/weekly` — Weekly report KPIs, round-tagged signal distribution, excluded infra counts, top patterns, release comparison.
- `POST /api/v1/workbench/pipeline/run` — Execute S1–S9 weekly analysis (also scheduled via Celery beat; fingerprint attribution reuse & 15–20 card audit sampling cap).
- `GET /api/v1/workbench/patterns` / `PATCH /api/v1/workbench/patterns/{pattern_id}` (reviewer-only ignore / status update) / `POST /api/v1/workbench/patterns/merge` (reviewer-only soft-merge).
- `GET /api/v1/workbench/proposals` / `POST /api/v1/workbench/proposals/{proposal_id}/review` — Reviewer-only proposal approval/edit/rejection.
- `POST /api/v1/workbench/s8b/verify` — Full S8b check on merged clean worktree + enterprise package validation, freeze immutable candidate Git Tag.
- `GET /api/v1/workbench/audit-sample` / `POST /api/v1/workbench/audit-sample/{card_id}` — Weekly 15–20 attribution audit queue read & reviewer-only accuracy grading (`human_audit_accurate`, `human_audit_note`).
- `GET /api/v1/workbench/configs` — Browse active `SKILL.md`, references, Classification Profile, enterprise policy, output spec.
- `GET /api/v1/releases` / `GET /api/v1/releases/active` / `GET /api/v1/releases/{release_id}` — List release timeline, fetch current active release for Shell top bar, inspect dual receipts & audit events.
- `POST /api/v1/releases` — Reviewer-only unified release entrypoint supporting `release_kind`:
  - `standard`: requires `PASS` batch with **`is_standard_release=True`**, zero open `rule_triggered`, matching digests, and `proposal_ids[]`;
  - `kb_cold_start`: allows `expected_old_snapshot_id=NULL`, requires ready snapshot + Wiki batch sampling & Git CI receipt; skips Platform A and immediately sets `activated_at`, `status='completed'`;
  - `kb_emergency_disable`: requires ready revision snapshot + Git CI + 30s retrieval smoke receipt bound to `target_snapshot_id` + **strict snapshot diff check proving ONLY the specified target item(s)' disable change occurred**; skips Platform A and immediately sets `activated_at`, `status='completed'`;
  - Persists row (`pending_operation='activate'`) guarded by `idx_releases_single_open`; on completion `apps/worker` calls `workbench.facade.mark_released(release_id, proposal_ids, activated_at)`.
- `POST /api/v1/releases/{release_id}/resume` — Reviewer-only crash recovery for a release stuck at `kb_switched` after worker restart (re-queries Platform A using persisted `pending_operation` and completes or pauses at `PENDING_MANUAL_CONFIRM`).
- `POST /api/v1/releases/{release_id}/manual-confirm` — Reviewer-only idempotent decision (`complete_release` | `rollback_compensate`) validated strictly against persisted `pending_operation (activate | rollback)`.
- `POST /api/v1/releases/{release_id}/rollback` — Reviewer-only coordinated rollback: inserts a new `release_kind='rollback', pending_operation='rollback'` row acquiring `idx_releases_single_open` (blocking concurrent releases!), verifies current live start state, rolls back Platform A + KB snapshot, and notifies `workbench.facade` to revert pattern/proposal states.
- `GET /api/v1/releases/{release_id}/live-observation` — 2-week live observation dashboard (by `release_id`, anchored on `activated_at`, net exposure days, effective `lineage_id` families, unqueried ratio, ±30m vs out-of-window mismatch alert, low-sample warning).

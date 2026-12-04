# 08: Eval Multi-Tag Query, Repro Admission & Immutable Batch Manifest (M3)

- **Milestone**: M3 · Evaluation Engineering & Gate
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `07: KB 5-Filter Retrieval, Local Embed/Rerank, Dual Toolbox CLI/MCP & ANTI-03`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§3), `contracts/api.md` (§4), `contracts/ports.md` (§4), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§3.3, §3.4, §4.1)

## What to Build
Implement the dataset governance and batch orchestration half of `domains/evaluation/` (`facade.py` + `_internal/`), strictly honoring the Stage 1–2a separate-DB ownership boundary (all sample/dataset/run operations route strictly through `EvalServicePort` writing to `legacy_eval` schema in local mock, while `domains/evaluation` writes ONLY `public.eval_batch_manifests` with ZERO cross-DB FKs or joins!):
1. **Multi-Dimensional Sample Management & Repro Admission Gate (via `EvalServicePort`)**:
   - CRUD + heatmap aggregation (`language × eval_category_code × difficulty`) over `legacy_eval.eval_samples` and immutable `legacy_eval.eval_sample_versions`;
   - Promoting a collected production task to a `must_fix` eval sample requires `repro_env_meta` and passing a reproduction check (`POST /api/v1/eval/samples/{sample_id}/verify-repro`) before `status` transitions from `draft_unverified` → `active`;
   - Dataset release freeze (`eval_dataset_releases`) locking `(sample_id, sample_version)` + `manifest_sha256`; sample deactivation uses `status='excluded'` (never hard-deleting frozen versions).
2. **API 3 Multi-Tag Query with Overlapping Rule Dedup & Exact Capacity Math** (`POST /api/v1/eval/samples/query`):
   - Support `AND/OR/IN` across `language`, `build_tool`, `eval_category_code`, `difficulty`, `entry_scenario`, `expected_disposition`, `product_id`, `is_must_pass`, `custom_tags`;
   - Deduplicate overlapping tag rule groups strictly by `(sample_id, sample_version)` taking **`max(repeats)`**;
   - Explicitly separate and return: **`paired_runs`** (`sum(repeats)`), **`total_executions`** (`paired_runs * 2`), **`estimated_container_hours`** (`total_executions * avg_duration_min / 60`, e.g. 1 sample × 3 repeats = 3 pairs = 6 executions × 25 min = **2.5 container-hours**), `available_concurrency`, `estimated_p95_minutes`, and `p95_estimation_basis` (`historical_p95 | heuristic_from_avg`).
3. **Immutable Batch Manifest (Auto-Including Full MustPass) & Backward-Compatible API 1 / API 2 Dispatch**:
   - Before dispatching any trial, verify `dataset_version` & `dataset_manifest_sha256` via `EvalServicePort.get_dataset_release`; **when `is_standard_release=True`, server automatically merges user tag rules + ALL active `is_must_pass=True` samples from `dataset_version` (repeat ≥ 1) + configured cross-scenario sample slice before deduplicating by `(sample_id, sample_version)` taking `max(repeats)`**;
   - Freeze immutable `public.eval_batch_manifests` locking `dataset_version`, `dataset_manifest_sha256`, `optimization_goal`, deduped `frozen_samples` (binding arm-specific `(baseline_sample_version, candidate_sample_version)` for policy-migrated samples), skill digests, S8b evidence columns, snapshots, and gate rule version;
   - Dispatch via `EvalServicePort.trigger_run` passing immutable `(sample_id, sample_version)` and `idempotency_key` (`409 Conflict` on same key + different payload); support legacy single-sample `{legacy_eval_id}` calls (`batch_run_id=NULL`, server auto-generates `idempotency_key="legacy:<eval_id>:<uuid4>"`);
   - Active `ENV_INFRA_ERROR` retry (`attempt_seq + 1`, `retry_of_uuid`) updates old `is_effective_attempt=FALSE` **BEFORE** inserting/marking new `is_effective_attempt=TRUE` inside a single DB transaction (avoiding non-deferrable partial unique index `idx_eval_runs_single_effective` conflict!) while preserving ALL prior candidate violation records;
   - Expose `GET /api/v1/eval/batches`, `POST /api/v1/eval/batches`, `GET /api/v1/eval/batches/{batch_run_id}`, and verify API 2 echoed `actual_sample_version`, `actual_enterprise_bundle_sha256`, `duration_sec`, `token_usage`, and `HostVerificationReceipt` (v1.0).

## Explicitly Out of Scope
- Do NOT implement anti-fake-fix scanning or gate evaluation logic yet (Ticket 09).
- Do NOT enforce Dev/Holdout split (keep `split='regression'`).

## Acceptance Criteria & Verification Scenarios
- [ ] **Separate-schema (`legacy_eval` vs `public`) end-to-end test**: freeze `ds-v1.0` in `legacy_eval` → create batch in `public` → trigger runs in `legacy_eval`, succeeding with ZERO cross-schema FKs or direct SQL joins from `domains/evaluation`.
- [ ] **Server-side MustPass completeness test**: submitting a standard release batch selecting ONLY `language='java'` while `ds-v1.0` also contains active `Python` MustPass samples automatically includes all Python MustPass samples in `frozen_samples` (deduped via `max(repeats)`).
- [ ] **Exact capacity math test**: 1 sample with `repeats=3` and `avg_duration_min=25` returns `paired_runs=3`, `total_executions=6`, `estimated_container_hours=2.5`, and explicit `p95_estimation_basis`.
- [ ] Legacy `{eval_id}` API 1 call auto-generates `idempotency_key` and persists with `batch_run_id=NULL`; BWD duplicate trigger returns `200`/`409`; concurrent retry cleanly flips old→`FALSE` then new→`TRUE` in one transaction without leaving two effective rows.
- [ ] Unreproduced production task cannot become `active` `must_fix` until repro passes; `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report covering dedup/capacity math, immutable version reads, idempotency 200/409, single effective attempt retry, and repro admission gate.
2. Seeded rich demo dataset **`ds-v1.0` with 80–120 evenly distributed samples** across `Java / C++ / Python / Go × categories × easy/medium/hard` (including ~30 active MustPass, ~15 `must_handoff_or_ban`, and a few `draft_unverified`/`suspect_defect` rows) in `scripts/seed_demo.py`, plus fast demo mode in `EvalServiceMock` completing newly submitted batches in **1–2 seconds** with realistic durations, tokens, 5-state replay, and optional pending `rule_triggered` findings for live demos.
3. Update `tasks/STATUS.md` marking `08` as `done`.

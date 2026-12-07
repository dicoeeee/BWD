# 08: Eval Multi-Tag Query, Repro Admission & Immutable Batch Manifest (M3)

- **Milestone**: M3 · Evaluation Engineering & Gate
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `07: KB 5-Filter Retrieval, Local Embed/Rerank, Agent HTTP Tools & ANTI-03`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§3), `contracts/api.md` (§4), `contracts/ports.md` (§4), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§3.3, §3.4, §4.1)

## What to Build
Implement the dataset governance and batch orchestration half of `domains/evaluation/` (`facade.py` + `_internal/`), strictly honoring the Stage 1–2a separate-DB ownership boundary (all sample/dataset/run operations route strictly through `EvalServicePort` writing to `legacy_eval` schema in local mock, while `domains/evaluation` writes ONLY `public.eval_batch_manifests` with ZERO cross-DB FKs or joins!):
1. **Multi-Dimensional Sample Management & Repro Admission Gate (via `EvalServicePort`)**:
   - CRUD + heatmap aggregation (`language × eval_category_code × difficulty`) over `legacy_eval.eval_samples` and immutable `legacy_eval.eval_sample_versions`;
   - Promoting a collected production task to a `must_fix` eval sample requires `repro_env_meta` and passing a reproduction check (`POST /api/v1/eval/samples/{sample_id}/verify-repro`) before `status` transitions from `draft_unverified` → `active`; **updating an existing production sample MUST inherit/preserve `source_task_id` (never drop or clear it to `None` when omitted — align mock `eval_samples.py` in this ticket)**, and editing sample prompt/bundle or `repro_env_meta` into a new version requires passing `verify-repro` against **that new version** before becoming `active`;
   - Dataset release freeze (`eval_dataset_releases`) locking `(sample_id, sample_version)` + `manifest_sha256`; sample deactivation uses `status='excluded'` (never hard-deleting frozen versions). **Sample input bundle immutability (lightweight, no `schema.sql` or `ObjectStoragePort` versioning change)**: store sample input bundles under content-addressed URIs (or in local Mock fold managed-object bundle bytes SHA-256 into the version digest / execution check so overwriting the same key cannot cause cross-arm drift).
2. **API 3 Multi-Tag Query with Overlapping Rule Dedup & Exact Capacity Math** (`POST /api/v1/eval/samples/query`):
   - Support `AND/OR/IN` across `language`, `build_tool`, `eval_category_code`, `difficulty`, `entry_scenario`, `expected_disposition`, `product_id`, `is_must_pass`, `custom_tags`;
   - Deduplicate overlapping tag rule groups strictly by `(sample_id, sample_version)` taking **`max(repeats)`**;
   - Support optional `is_standard_release` (and `dataset_version`) so API 3 preview shares the **exact same MustPass + cross-scenario auto-merge and `max(repeats)` dedup rules** as batch creation;
   - Explicitly separate and return: **`paired_runs`** (`sum(repeats)`), **`total_executions`** (`paired_runs * 2`), **`estimated_container_hours`** (`total_executions * avg_duration_min / 60`, e.g. 1 sample × 3 repeats = 3 pairs = 6 executions × 25 min = **2.5 container-hours**), `available_concurrency`, `estimated_p95_minutes`, and `p95_estimation_basis` (`historical_p95 | heuristic_from_avg`).
3. **Immutable Batch Manifest (Auto-Including Full MustPass) & Backward-Compatible API 1 / API 2 Dispatch**:
   - Before dispatching any trial, verify `dataset_version` & `dataset_manifest_sha256` via `EvalServicePort.get_dataset_release`; **when `is_standard_release=True`, server automatically merges user tag rules + ALL active `is_must_pass=True` samples from `dataset_version` (repeat ≥ 1) + configured cross-scenario sample slice before deduplicating by `(sample_id, sample_version)` taking `max(repeats)`**;
   - **Persist frozen immutable `public.eval_batch_manifests` BEFORE dispatching any run** (with fixed `batch_run_id` / submission idempotency key), locking `dataset_version`, `dataset_manifest_sha256`, `optimization_goal`, deduped `frozen_samples`, skill digests, S8b evidence columns, snapshots, and gate rule version. **Dual-arm version binding**: non-migrated samples use the frozen dataset version on both arms; policy-migrated samples require an explicit confirmed `(baseline_sample_version, candidate_sample_version)` mapping on batch submit — server verifies both versions exist, `candidate_sample_version` matches the frozen `dataset_version` member version, and each migrated sample forms exactly 1 pair;
   - Dispatch via `EvalServicePort.trigger_run` passing immutable `(sample_id, sample_version)` and deterministic `idempotency_key` (`409 Conflict` on same key + different payload). **Crash-recoverable batch dispatch (no new table/state machine)**: on restart or retry of the same batch, replay `trigger_run` from the persisted frozen manifest with the same deterministic `idempotency_key`s to reclaim existing `run_uuid`s so both arms complete and each trial runs only once. Support legacy single-sample `{legacy_eval_id}` calls (`batch_run_id=NULL`, server auto-generates `idempotency_key="legacy:<eval_id>:<uuid4>"`);
   - Active `ENV_INFRA_ERROR` retry (`attempt_seq + 1`, `retry_of_uuid`) updates old `is_effective_attempt=FALSE` **BEFORE** inserting/marking new `is_effective_attempt=TRUE` inside a single DB transaction (avoiding non-deferrable partial unique index `idx_eval_runs_single_effective` conflict!). **Align effective-attempt rule with design §3.4 (highest non-canceled `attempt_seq`)**: if a retry attempt is canceled, flip the canceled row to `FALSE` and restore the prior highest non-canceled attempt to `TRUE` (if any) in the same transaction, while preserving ALL prior candidate violation records;
   - Implement read-only `EvalServicePort.list_batch_runs(batch_run_id)` (see `contracts/ports.md §4`) returning ALL attempts in a batch (incl. `arm`, `sample_id`, `repeat_idx`, `attempt_seq`, `is_effective_attempt`, and superseded prior attempts) for Ticket 09 gate & full-history safety scanning; expose `GET /api/v1/eval/batches`, `POST /api/v1/eval/batches`, `GET /api/v1/eval/batches/{batch_run_id}`, and verify API 2 echoed `actual_sample_version`, `actual_enterprise_bundle_sha256`, `duration_sec`, `token_usage`, and `HostVerificationReceipt` (v1.0).

## Explicitly Out of Scope
- Do NOT implement anti-fake-fix scanning or gate evaluation logic yet (Ticket 09).
- Do NOT enforce Dev/Holdout split (keep `split='regression'`).

## Acceptance Criteria & Verification Scenarios
- [x] **Separate-schema (`legacy_eval` vs `public`) end-to-end test**: freeze `ds-v1.0` in `legacy_eval` → create batch in `public` → trigger runs in `legacy_eval`, succeeding with ZERO cross-schema FKs or direct SQL joins from `domains/evaluation`.
- [x] **Server-side MustPass completeness test**: submitting a standard release batch selecting ONLY `language='java'` while `ds-v1.0` also contains active `Python` MustPass samples automatically includes all Python MustPass samples in `frozen_samples` (deduped via `max(repeats)`).
- [x] **Exact capacity math & preview parity test**: 1 sample with `repeats=3` and `avg_duration_min=25` returns `paired_runs=3`, `total_executions=6`, `estimated_container_hours=2.5`, and explicit `p95_estimation_basis`; API 3 preview with `is_standard_release=True` matches the created batch's exact sample set, repeats, total executions, and container-hours.
- [x] **Mid-batch crash recovery & policy-migration dual-arm tests**: (1) interrupting dispatch mid-batch and retrying/restarting replays the persisted frozen manifest via deterministic `idempotency_key`s, completing both arms with each trial executed once; (2) policy-migrated sample declared with explicit `(v1 handoff, v2 fix)` validates both versions exist & `candidate_sample_version` equals `ds-v1.0`, creates 1 pair, and API 2 echoes `v1` on baseline and `v2` on candidate; `list_batch_runs` returns both effective and superseded attempts.
- [x] Legacy `{eval_id}` API 1 call auto-generates `idempotency_key` and persists with `batch_run_id=NULL`; BWD duplicate trigger returns `200`/`409`; concurrent retry cleanly flips old→`FALSE` then new→`TRUE` in one transaction without leaving two effective rows; **canceled retry test** (`ENV_INFRA_ERROR` → retry → cancel retry) flips canceled row `FALSE` and restores prior highest non-canceled attempt to `TRUE` in one transaction while retaining prior candidate violation evidence.
- [x] Unreproduced production task cannot become `active` `must_fix` until repro passes; **editing an existing production sample preserves `source_task_id` and requires passing `verify-repro` on the new version before activation**; sample input bundle content immutability prevents cross-arm drift on same-key overwrite; `make arch-check`, `make test`, `make openapi`, and `make web-verify` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report covering dedup/capacity math & preview parity, immutable version & bundle reads, policy-migration dual-arm binding, mid-batch recovery, idempotency 200/409, single effective attempt retry & cancel restoration, `list_batch_runs`, and repro admission gate (incl. `source_task_id` preservation).
2. Seeded rich demo sample pool in `scripts/seed_demo.py`: **80–120 evenly distributed `active` samples frozen into `ds-v1.0`** across `Java / C++ / Python / Go × categories × easy/medium/hard` (including ~30 active MustPass and ~15 `must_handoff_or_ban`), **plus a few `draft_unverified`/`suspect_defect` samples left in the management pool (verified NOT included in frozen `ds-v1.0`)**, plus fast demo mode in `EvalServiceMock` completing newly submitted batches in **1–2 seconds** with realistic durations, tokens, 5-state replay, and optional pending `rule_triggered` findings for live demos.
3. Submit `08` as `in_review` in this ticket and `tasks/STATUS.md` and stop for three-way acceptance.

## 2026-12-07 本地验证与三方验收交接

基线 `1408b89`。交付评测样本版本和复现准入、API 1–3、提交前冻结与断点重放、双臂历史和取消恢复，以及 `ds-v1.0` 演示数据。全部验证使用仓内夹具。

- `make arch-check` 通过 7 项分层契约、7 项架构测试、Ruff、mypy（131 个文件）及 ESLint。 [架构日志](../artifacts/acceptance/08/arch-check.log)
- `make test` 实跑 **479 passed, 1 skipped**，跳过项为可选 iCode 实机烟测。样本、运行、批次、HTTP 与演示专项 **55 passed**。 [全量日志](../artifacts/acceptance/08/test.log) · [专项逐项结果](../artifacts/acceptance/08/targeted.log)
- `make openapi`、`make web-verify`、`make seed` 通过。工作库回读 96 个活跃样本、96 个不同输入，另有 4 个待管理样本。快速模式完成 192 次双臂执行并从 HTTP 读回全部结果，耗时 1.038 秒。 [验收记录](../artifacts/acceptance/08/README.md) · [变更文件](../artifacts/acceptance/08/files.txt)

## 第 1 轮返工 · 2026-12-07

状态保持 `in_review`。单次运行按冻结清单校验试次及补跑，缺失输入的样本支持仅更新治理状态。策略迁移按两个版本分别估算耗时，并核对生产必修旧版的复现凭据。编辑恢复早期生产来源，新增版本统一进入 `regression`。一期评测读取在内部跨产品共享，治理写操作限评审员。

| 实跑命令 | 验收结果 |
| --- | --- |
| `make arch-check` | 7 项分层契约、7 项架构测试、Ruff、mypy（132 个文件）和 ESLint 通过。 |
| `make test` | **499 passed, 1 skipped**（可选 iCode 实机烟测）。本轮新增回归 **20 passed**，工单 08 评测专项 **75 passed**。 |
| `make openapi` | OpenAPI 与前端类型生成通过。 |
| `make web-verify` | TypeScript 类型检查和生产构建通过。 |

P2 记录沿用已决策的边界，针对未上线旧代码“先复现后覆写原文件”的兼容处理继续留待后续。[本轮验收包](../artifacts/acceptance/08/rework-1/README.md) · [改动清单](../artifacts/acceptance/08/rework-1/files.txt)

## 第 2 轮返工 · 2026-12-07

状态保持 `in_review`，基线 `1408b89`。迁移基线与新数据集冻结均按所选生产必修版本的实际输入复核历史凭据。重复提交批次时，契约校验后的 JSON 保留类型区分，合法原样重放可复用原运行。旧版本经 PATCH 恢复的生产来源与样本列表回读一致。

| 实跑命令 | 验收结果 |
| --- | --- |
| `make arch-check` | 7 项分层契约、7 项架构测试、Ruff、mypy（132 个文件）和 ESLint 通过。 |
| `make test` | **513 passed, 1 skipped**（可选 iCode 实机烟测）。本轮新增回归 **14 passed**，工单 08 评测专项 **89 passed**。 |
| `make openapi` | OpenAPI 导出与前端类型生成通过。 |
| `make web-verify` | TypeScript 类型检查和生产构建通过。 |

一期内部共享读取与上轮关于覆写原输入文件的 P2 决策继续适用。[第 2 轮验收包](../artifacts/acceptance/08/rework-2/README.md) · [改动清单](../artifacts/acceptance/08/rework-2/files.txt)

## 第 3 轮返工 · 2026-12-07

基线 `1408b89`，状态保持 `in_review`。省略 `sample_ids` 时，冻结从同一条 PostgreSQL 查询获得全部活跃成员、各自当前版本、历史生产来源及复现凭据，随后用这份结果完成准入并写入清单。

旧实现在先启用 B、再排除 A 的交错中只收录了 C，尽管全程都有 A 或 B 同时活跃。只移除行锁的对照实验又复现了 C 的 v1 借用 v2 的复现凭据。两个并发用例分别覆盖这两种错误，另有回归验证活跃样本缺失当前版本行时整批拒绝。[三审验收包](../artifacts/acceptance/08/rework-3/README.md) · [本轮改动](../artifacts/acceptance/08/rework-3/files.txt)

- `make arch-check` 通过 7 项分层契约、7 项架构测试、Ruff、mypy（132 个文件）和 ESLint。[架构日志](../artifacts/acceptance/08/rework-3/arch-check.log)
- `make test` 实跑 **516 passed, 1 skipped**（可选 iCode 实机烟测），耗时 426.08 秒。并发与二审边界专项 **19 passed**。[全量日志](../artifacts/acceptance/08/rework-3/test.log) · [专项日志](../artifacts/acceptance/08/rework-3/targeted.log)

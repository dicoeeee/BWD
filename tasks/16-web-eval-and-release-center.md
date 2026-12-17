# 16: Web Menu ④ Tiered Eval Picker, Paired Gate Report & Multi-Skill Release Center (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `09: Verifiers, Anti-Fake-Fix 3-State Engine, Paired Gate & ANTI-01`, `12: Unified release_id Orchestrator, Multi-Skill Rollback, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`, `13: Web Design System Shell, Multi-Skill Context, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.2, §5), `01_phase1_design/BWD_多Skill演进与分层分级评测增补设计.md`, `contracts/api.md` (§4, §5), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§4.5)

## What to Build
Implement Menu ④ `评测与发布中心` (`web/src/features/evaluation/`), completing the end-to-end Multi-Skill + Tiered-Eval BWD Phase 1 platform (**zero schema changes**, `PlatformAPort` untouched):
1. **Sub-tab 1 · 候选版本与对比评测报告**:
   - **Minimal read-only backend additions (zero schema change)**: (a) add `GET /api/v1/eval/datasets` via `EvalServicePort.list_dataset_releases()`; (b) replace untyped `gate_report_json` (`unknown`) with a **named Pydantic model** exported to OpenAPI (backward-compatible with legacy `gate_report_json` rows missing `tag_slices` via `refresh_batch` recompute or clean empty default), adding a thin read-only **`tag_slices`** breakdown inside `domains/evaluation/_internal/gate.py` computed strictly from **frozen sample version snapshots and effective pairs** (`language`, `eval_category_code`, `difficulty`, `sample_tier`, `sample_grade`: baseline vs candidate pass rate & mean duration — zero gate-logic change).
   - **Multi-Skill & Tiered Eval Picker + Batch Submission Panel**: select target **`skill_id`** (defaulting from `SkillSelector`, required for submission), populate frozen datasets from `GET /api/v1/eval/datasets`, passed S8b candidates filtered by `skill_id` from `GET /api/v1/workbench/s8b/receipts`, and active baseline from `GET /api/v1/releases/active?skill_id=...`; combine tag rules (`sample_tier`, `sample_grade`, `language`, `build_tool`, `eval_category_code`, `difficulty`, `entry_scenario`, `expected_disposition`, `product_id`, `project_id`, `repo_id`, `is_must_pass`, `custom_tags`, `repeats`) + **pre-declared optimization goal selector** (hiding/disabling `delivery_reliability` when `mr_pipeline` is unsupported by the Skill); **explicitly pass the exact same `skill_id`, `is_standard_release`, `dataset_version`, `rules`, `repeats`, and `policy_migrations` to both API 3 preview and `POST /api/v1/eval/batches`** (reusing same `batch_run_id` on timeout retry); display **applicable vs excluded summary, Tier 1 (`generic` P0) & Tier 2 (`scoped` P0) planned counts, deduped sample count, `paired_runs`, `total_executions`, `estimated_container_hours`, available concurrency, and `estimated_p95_minutes` (with `p95_estimation_basis` & warning badge)**.
   - **Paired Gate Report & Release Action**: displays `skill_id`, frozen batch manifest digests, Gate 4-state pill (`PASS` / `PENDING_REVIEW` / `BLOCK` / `INCONCLUSIVE`) + full `gate_reasons[]` list, **Tier 1 Generic P0 vs Tier 2 Scoped P0 & per-declared-entry passing coverage cards**, `effective_pairs / planned_pairs`, **dedicated「策略迁移验收」card**, **5-State Paired Replay breakdown**, tag-grouped ECharts comparison **strictly backed by typed `tag_slices`**, **drill-down review drawer for pending `rule_triggered` findings**, AND reviewer **「批准并发布」(`POST /api/v1/releases`)** button driven by `GET /api/v1/releases/eligibility?batch_run_id=...` + `is_bwd_reviewer` (authoritative in-lock `409` refreshes failure reasons).
2. **Sub-tab 2 · 分层分级评测集管理**:
   - ECharts **`Language × Category × Difficulty` Coverage Heatmap** + filterable table by **`sample_tier` (`generic | product | project | repo`) & `sample_grade` (`p0_must_pass | p1_core | p2_extended`)**;
   - Supports product/project self-service authoring of scoped non-P0 samples (strictly reflecting backend write auth: disabling `generic` authoring, P0 edits, `verify-repro`, and `datasets/freeze` for non-reviewers with clear permission hints), batch tagging / difficulty / MustPass / lineage merge, "触发复现准入校验", suspect defect triage, and "冻结新版本评测集" dialog.
3. **Sub-tab 3 · 多 Skill 发布与回滚记录**:
   - **Active Fleet Strip**: compact summary of **active global KB snapshot** + **each visible Skill's live release/version** (clicking any Skill filters timeline or opens its observation);
   - Unified `release_id` timeline (`GET /api/v1/releases`, filterable by `skill_id`, supporting deep-link **`/evaluation?tab=releases&release_id=<id>`**) showing `release_kind` (`standard | kb_cold_start | kb_emergency_disable | rollback`), affected `skill_id` (or「全局 KB」badge for pure-KB releases), coordinated Platform A + BWD snapshot receipts & audit events, **plus pure-KB release dialog (`kb_cold_start` / `kb_emergency_disable`, honoring `/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=<id>` from Ticket `14` and clearly warning that KB changes affect all Skills globally)**;
   - **Explicit `PENDING_MANUAL_CONFIRM` Alert Banner & Decision Modal**: per Ticket `12`'s **2×2 matrix (`activate | rollback × complete_release | rollback_compensate`)**, explicitly displays final online Skill version (for target `skill_id`), bundle digest & global KB snapshot for each button (including `kb_preserved` clarity on Skill-only rollback), supports human-verified values on Platform A query failure, idempotent same-decision replay & opposite-decision `409`;
   - **2-Week Live Observation Dashboard**: ECharts trend by `release_id`, clearly disclosing **net exposure days (anchored on `activated_at`, capped at same-Skill next effective release), effective `lineage_id` families, intervening global KB switch (`kb_confounding_events[]`) annotations, unqueried ratio, ±30m vs out-of-window mismatch alert, and low-sample indicator**, plus 1-click rollback button.

## Explicitly Out of Scope
- Do NOT implement Stage 2b Celery queue/DB operational migration UI (tracked in `tasks/STATUS.md` Enterprise Rollout Checklist) or schema changes.

## Acceptance Criteria & Verification Scenarios
- [x] **End-to-End Multi-Skill Batch → Gate → Release Playwright Flow (`web/e2e/16-web-eval-release.spec.ts`)**: opening `/evaluation`, select target `skill_id`, frozen dataset (`GET /api/v1/eval/datasets`), S8b receipt (`GET /api/v1/workbench/s8b/receipts`), and tag rules (asserting preview & submitted manifest match item-by-item on `skill_id`, `is_standard_release`, `dataset_version`, `rules`, `repeats`, `policy_migrations`, Tier 1/2 P0 counts, `paired_runs`, `total_executions`, `estimated_container_hours`, and `p95_estimation_basis`; timeout retry reuses same `batch_run_id`) → submit `POST /api/v1/eval/batches` → inspect typed Gate report (Tier 1/2 breakdown, per-entry passing coverage, 5-state replay, Policy Migration, immutable `tag_slices` after editing live sample tags, findings drawer waiving 1 of 2 pending findings still blocks release) → verify non-standard `PASS`, stale `PASS`, and `eval_dir=NULL` cannot release (`409` refreshes reasons) → reviewer clicks **「批准并发布」(`POST /api/v1/releases`)** → verify new `release_id` binds `batch_run_id` & `skill_id`, reaches `completed`, and updates `GET /api/v1/releases/active`!
- [x] Pure-KB emergency disable dialog (`/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=<id>`) executes cleanly and surfaces global KB impact; `PENDING_MANUAL_CONFIRM` modal verifies 2×2 targets, human-verified input on Platform A query failure, idempotent replay, and opposite-decision `409`; Sub-tab 2 Heatmap & Tier/Grade management verify Light & Dark rendering, product author non-P0 edit allowed vs P0/`generic` disabled, partial batch-edit isolation, and failed-repro exclusion from new freeze.
- [x] **`make demo` & `make demo-reset` Live Demo Verification**: running `make demo` starts the full local stack with seeded Multi-Skill & Tiered-Eval data (recorded in `demo-smoke.log`); submitting a batch completes ≤ 3s in fast mock mode; switching Platform A to `timeout_and_query_fails` via top-bar `MOCK MODE` popover and launching a real Skill release drives `PENDING_MANUAL_CONFIRM`, completes manual confirm, and `make demo-reset` cleanly restores initial demo state.
- [x] `make arch-check`, `make openapi`, `make web-verify`, and `make test` ALL pass across the entire repository with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow** and zero schema diff.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/16-web-eval-release/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `openapi.log`, `targeted.log`, `test.log`, `schema-zero-diff.log`, `demo-smoke.log`, `web-verify.log` (raw `console.error=0 / pageerror=0 / 5xx=0 / overflow=0`).
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/16-web-eval-release/`** *(follow `web/DESIGN_SYSTEM.md §5`)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Paired Gate Report + Tier 1/2 P0 + 5-state replay + Policy Migration)
   - `03-interactive-tag-picker-capacity.png` (Sub-tab 1 Multi-Skill & Tiered picker with live `paired_runs / total_executions / container-hours`; Sub-tab 2 Heatmap asserted in Playwright)
   - `04-interactive-pending-manual-confirm.png` (`PENDING_MANUAL_CONFIRM` 2×2 modal over 2-week live observation trend explicitly selecting historical activated `rel-002` with `release_id` labeled)
   - `05-empty-state.png` (real empty tag-filter query result on Eval Dataset tab, zero HTTP 500)
   - `06-embed-mode.png` (`/evaluation?embed=1`)
3. Submit `16` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance. Track **Ticket `16` sign-off** separately from **all-tickets (`01`–`16`) `done` / entering Enterprise Rollout Sign-Offs**.

## Local verification · 2026-12-16

The four checks above record local Mock verification. Ticket 16 awaits three-way acceptance. Phase 1 sign-off and the enterprise gates remain open.

- [Evidence and reproduction steps](../artifacts/acceptance/16-web-eval-release/README.md) · [Changed files](../artifacts/acceptance/16-web-eval-release/files.txt)
- `make arch-check` and `make openapi` passed. Database definitions, ORM models, migrations and `PlatformAPort` are unchanged.
- `make test` passed 1,370 tests with one opt-in live iCode smoke test skipped. `make web-verify` passed 68 tests, including 12 for this ticket. The six official screenshots have zero raw console errors.
- `make demo` and `make demo-reset` verified fault recovery and seed restoration. The 62-execution batch took 2.141 s using Xcode's Git directly. The default macOS launcher exceeded 3 s in two runs. See [timings](../artifacts/acceptance/16-web-eval-release/demo-timings.log).

## Rework 1 · 2026-12-16

All three P1 findings have local regression coverage. The ticket remains `in_review` for three-way acceptance. The enterprise rollout gates remain pending.

- Default reports pin the reviewed batch before exposing approval. A rejected release keeps the original reasons visible when a peer submits another PASS.
- A Skill-only rollback binds compatibility to the reviewed snapshot and rechecks it under the release lock. A stale confirmation returns 409 and requires a new decision.
- The new-sample form requests create-only writes. Edits check version and status, while tag appends merge with the latest locked head.
- `make arch-check`, `make openapi`, `make test` (1,376 passed, one opt-in live iCode skip) and `make web-verify` (74 passed, including six concurrency scenarios) passed. No database or PlatformAPort changes.
- `make demo` and `make demo-reset` verified manual recovery and reset. The default macOS Git entry ran three consecutive 62-execution batches in 2.457, 2.050 and 2.239 seconds.

[Rework evidence and screenshots](../artifacts/acceptance/16-web-eval-release/rework-1/README.md) · [Rework files](../artifacts/acceptance/16-web-eval-release/rework-1/files.txt)

## Rework 2 · 2026-12-16

The ticket remains `in_review` for three-way acceptance. E1–E3 remain pending.

- API 3 returns planned members and a plan digest. The picker sends the digest for the displayed plan. A mismatch on first freeze returns 409 without persisting a batch or dispatching runs. The picker refreshes the plan and requires confirmation. Existing batches replay their frozen inputs.
- Browser tests cover P0 removal, an equal-duration P0 swap, 62 unchanged UUIDs on replay and removal of a stale exclusion alert. The edit recovery case waits for the new row, API readback and current heatmap layers. Three additional isolated runs passed.
- `make arch-check`, `make openapi`, `make test` (1,385 passed, one optional live iCode smoke skipped) and `make web-verify` (78 passed, 22 for this ticket) passed. No database schema or PlatformAPort changes.
- `make demo` and `make demo-reset` verified recovery and reset. Three consecutive fast-mode batches of 62 executions took 2.277, 2.053 and 2.122 seconds with the default Git entry.

[Rework evidence and screenshots](../artifacts/acceptance/16-web-eval-release/rework-2/README.md) · [Changed files](../artifacts/acceptance/16-web-eval-release/rework-2/files.txt) · [First rework screenshot pairs](../artifacts/acceptance/16-web-eval-release/rework-1/comparisons.md)

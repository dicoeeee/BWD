# 16: Web Menu ④ Multi-Tag Eval Picker, Paired Gate Report & Release Center (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `09: Verifiers, Anti-Fake-Fix 3-State Engine, Paired Gate & ANTI-01`, `12: Unified release_id Orchestrator, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`, `13: Web Design System Shell, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md`, `contracts/api.md` (§4, §5), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§4.5)

## What to Build
Implement Menu ④ `评测与发布中心` (`web/src/features/evaluation/`), completing the end-to-end BWD Phase 1 platform:
1. **Sub-tab 1 · 候选版本与对比评测报告**:
   - **Multi-Tag Eval Picker & Batch Submission Panel**: combine tag rules (`language`, `build_tool`, `eval_category_code`, `difficulty`, `entry_scenario`, `expected_disposition`, `product_id`, `is_must_pass`, `custom_tags`, `repeats`) + **pre-declared optimization goal selector** (`效果提升` / `效率优化` / `交付可靠性`); live-calls API 3 to display **deduped sample count, `paired_runs`, `total_executions`, total `estimated_container_hours`, available concurrency, and `estimated_p95_minutes` (with `p95_estimation_basis` label & warning badge if exceeding 24h routine / 4h hotfix target)**, AND provides a working **「提交对比评测批次」(`POST /api/v1/eval/batches`)** action populating the batch list (`GET /api/v1/eval/batches`);
   - **Paired Gate Report & Release Action**: displays frozen batch manifest digests (`generic_skill_sha256`, `enterprise_bundle_sha256`, `s8b_receipt_id`, `bwd_snapshot_id`, actual case sources), Gate 4-state pill (`PASS` / `PENDING_REVIEW` / `BLOCK` / `INCONCLUSIVE`) + full `gate_reasons[]` list, **dedicated「策略迁移验收」card**, **5-State Paired Replay breakdown** (`both_known`, `candidate_only_known`, `baseline_only_known`, `both_novel`, `source_unknown`), tag-grouped pass rate & latency ECharts comparison, **drill-down review drawer for pending `rule_triggered` findings (`GET /api/v1/eval/findings` + `POST /api/v1/eval/findings/{id}/review`)**, AND a working reviewer **「批准并发布」(`POST /api/v1/releases`)** button enabled strictly when `gate_status === 'PASS'`.
2. **Sub-tab 2 · 评测集管理**:
   - ECharts **`Language × Category × Difficulty` Coverage Heatmap**, multi-tag filter table, batch tagging / difficulty edit, "触发复现准入校验" button (`draft_unverified` → `active`), suspect defect triage, and "冻结新版本评测集" dialog.
3. **Sub-tab 3 · 发布与回滚记录**:
   - Unified `release_id` timeline (`GET /api/v1/releases`, `GET /api/v1/releases/{release_id}`) showing `release_kind` (`standard | kb_cold_start | kb_emergency_disable | rollback`), coordinated Platform A Skill + BWD composite snapshot receipts & audit events;
   - **Explicit `PENDING_MANUAL_CONFIRM` Alert Banner & Decision Modal**: displays `pending_operation (activate | rollback)` and timeout/in-flight/digest-mismatch/third-version details and allows engineer to click「继续完成」or「执行回滚补偿」;
   - **2-Week Live Observation Dashboard**: ECharts trend by `release_id`, clearly disclosing **net exposure days (anchored on `activated_at`), effective `lineage_id` families, unqueried task ratio, ±30m transition-window vs out-of-window mismatch alert**, and low-sample indicator, plus 1-click coordinated rollback button.

## Explicitly Out of Scope
- Do NOT implement Stage 2b Celery queue/DB operational migration UI (tracked in `tasks/STATUS.md` Enterprise Rollout Checklist).

## Acceptance Criteria & Verification Scenarios
- [ ] **End-to-End Batch → Gate → Release Playwright Flow (`web/e2e/16-web-eval-release.spec.ts`)**: select tag rules (verifying live `paired_runs`, `total_executions`, `estimated_container_hours`, and `p95_estimation_basis`) → click **「提交对比评测批次」(`POST /api/v1/eval/batches`)** → inspect Gate report (5-state replay + Policy Migration + findings drawer) → reviewer clicks **「批准并发布」(`POST /api/v1/releases`)** → verify the newly created `release_id` appears live on the Release Timeline!
- [ ] Reviewing a pending `rule_triggered` finding in the report drawer updates gate state live; `PENDING_MANUAL_CONFIRM` modal works end-to-end against backend; Heatmap & 2-week live observation charts render cleanly in Light & Dark mode.
- [ ] **`make demo` & `make demo-reset` Live Demo Verification**: running `make demo` starts the full local stack with all rich seeded data (300–500 tasks across 4–6 weeks, 40–50 KB items, 80–120 eval samples, 4 releases); submitting a batch in UI completes within ≤ 3s in fast mock mode, switching Platform A to `timeout_and_query_fails` via the top-bar `MOCK MODE` popover triggers `PENDING_MANUAL_CONFIRM` live on screen, and `make demo-reset` cleanly restores the initial demo state.
- [ ] `make web-verify` + `make arch-check` + `make test` ALL pass across the entire repository with **0 console errors, 0 page errors, 0 HTTP 5xx**.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` + `make test` full end-to-end pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/16-web-eval-release/`**:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Paired Gate Report + 5-state replay + Policy Migration)
   - `03-interactive-tag-picker-capacity.png` (Multi-tag picker with live `paired_runs / total_executions / container-hours` + Coverage Heatmap)
   - `04-interactive-pending-manual-confirm.png` (`PENDING_MANUAL_CONFIRM` release decision modal + 2-week live dashboard)
   - `05-empty-state.png` (real empty tag-filter query result on Eval Dataset tab, zero HTTP 500)
   - `06-embed-mode.png` (`/evaluation?embed=1`)
3. Submit `16` as `in_review` in this ticket and `tasks/STATUS.md` (with screenshot paths) and stop for three-way acceptance (once signed off, local mock full-stack build is complete and ready for Enterprise Rollout Sign-Offs).

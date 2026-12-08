# 15: Web Menu ③ Evolution Workbench, `@git-diff-view/react` Review & Audit Sampling (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `11: Workbench Git Diff Proposals, Profile Sync Alerts & S8a/S8b Pre-Checks`, `13: Web Design System Shell, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.2, §5), `contracts/api.md` (§5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§8)

## What to Build
Implement Menu ③ `Skill 演进工作台` (`web/src/features/workbench/`), directly reusing `components/diff/GitDiffPanel.tsx` built in Ticket `13`:
1. **Sub-tab 1 · 问题模式库（Pattern Library）**:
   - Filterable table grouped/filtered by `primary_category`, displaying distinct status pills (`未见改善` vs `复发` vs `已解决`), 4-week occurrence trend sparkline backed by a **thin read-only `PatternView.weekly_trend: [{week_key, count, total, rate}]`** added in this ticket (distinct-task numerator over valid non-force-majeure weekly denominator aligned with `contracts/api.md §5.1`, `rate: null` on 0 denominator, soft-merged patterns rolled up to the surviving target), priority score, and improvement layer;
   - Supports **Soft-Merge modal** (explicitly noting old `pattern_id` is preserved for historical graph replay), ignore action (`PATCH /api/v1/workbench/patterns/{pattern_id}`), and deep-link jump **`/kb?node_ref=pat:PAT-...&snapshot_id=...`** to Menu ② graph centered on the original `PAT-*` anchor.
2. **Sub-tab 2 · 待审建议（Pending Proposals — Split Evidence & Git Diff Workbench）**:
   - Left pane: proposal's **frozen, authorization-filtered `evidence_cards[]`** (fetching full bodies via existing audit preview endpoint — never drifting across weeks or leaking restricted-project tasks), attribution card summary, risk badge, S8a status pill (**highlighting `NEEDS_SPEC_REVIEW` with expandable impacted `behaviors.json / cases.json` clauses** and **Profile disposition-change banner listing `affected_eval_sample_ids` plus `policy_migrations[]` `(baseline_sample_version, candidate_sample_version)` & old/new expectations with confirm/reference controls**);
   - Right pane: shared `GitDiffPanel` showing unified/split Git Diff across Skill, enterprise configs, and KB repos;
   - Actions: Approve (passing **`expected_diff_sha256` & `expected_s8a_receipt_id`** so concurrent edits / stale receipts yield `409`; `s8a_blocked` disabled), Edit & Approve (must pass S8a rerun), Reject, **「新建紧急热修复」** (`POST /api/v1/workbench/proposals`), and Trigger S8b Merged Verification button (displaying actually merged approved `proposal_ids[]`).
3. **Sub-tab 3 · 企业配置与 Skill 浏览器**:
   - Read-only browser of active `SKILL.md`, references, Classification Profile (highlighting disposition column), enterprise repair policy, and output spec, with a **「发起定向修订」** CTA wired to `POST /api/v1/workbench/proposals` (opening the newly returned `proposal_id` directly in Sub-tab 2).
4. **Sub-tab 4 · 归因抽检（Weekly 15–20 Card Audit Queue）**:
   - Keeps existing Ticket `10` endpoint contract unchanged; displays weekly sampled cards (fixed 15–20 cap badge + reused-fingerprint badge), side-by-side task evidence and attribution verdict, explicit grading criteria copy (**「归因与分类均准确才点准确，任一有误点有误并填原因」**), 1-click "归因准确 / 归因有误" review passing **`expected_analysis_digest`** from `GET /api/v1/workbench/audit-sample` (handling `409` stale attribution cleanly by prompting refresh), and running accuracy gauge driven strictly by server `accurate / graded` (`0` graded renders **「尚未抽检」**).

## Explicitly Out of Scope
- Do NOT add multi-role RBAC approval workflows (Phase 1 BWD team review only).

## Acceptance Criteria & Verification Scenarios
- [ ] Pending proposal view renders Shiki-highlighted side-by-side Git Diff cleanly in Light & Dark mode, clearly surfaces `NEEDS_SPEC_REVIEW` impacted clauses, and shows frozen authorized `evidence_cards[]` (verified on a 2-week pattern containing 1 restricted-project card); **Playwright assertions verify Profile disposition-change banner + `affected_eval_sample_ids` + `policy_migrations[]`** (confirming a non-tag-matching migrated sample enters a new batch as 1 pair `v1` vs `v2`).
- [ ] Manual proposal creation（「发起定向修订」&「新建紧急热修复」→ opens returned `proposal_id`）, **optimistic approval counterexamples** (edit→S8a-fail cannot approve; two reviewers open same proposal and stale receipt returns `409`), S8b merged `proposal_ids[]` parity, `PatternView.weekly_trend` sparkline distinguishing opposite trends with equal sum `10` (`1,2,3,4` vs `4,3,2,1`), soft-merging two patterns, ignoring a pattern (`PATCH`), `/kb?node_ref=pat:PAT-...` deep links (both merged old anchor and empty linked-case hint on `PAT-DEMO-004`–`008`), and grading audit cards (`2/20` = `1` accurate + `1` inaccurate → `50%`, single authorized card, `expected_analysis_digest` `409` handling) all pass end-to-end.
- [ ] `make web-verify` + `make arch-check` pass with **0 console errors, 0 page errors, 0 HTTP 5xx**.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` full pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/15-web-workbench/`** *(captured against real local backend + seeded DB — follow `web/DESIGN_SYSTEM.md §5`: no `page.route()` mocking on `01`–`06`; put rework `before-*.png` vs `after-*.png` in `rework-N/`; optional simulated extreme states named `mock-*.png` only)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Pattern Library)
   - `03-interactive-proposal-diff-spec-review.png` (Split Git Diff + `NEEDS_SPEC_REVIEW` clause confirmation; Profile disposition-change banner & affected eval samples asserted in Playwright if seeded on a separate proposal)
   - `04-interactive-audit-sampling.png` (Weekly 15–20 attribution audit queue)
   - `05-empty-state.png` (real empty filter query result on Pattern Library, zero HTTP 500)
   - `06-embed-mode.png` (`/workbench?embed=1`)
3. Submit `15` as `in_review` in this ticket and `tasks/STATUS.md` (with screenshot paths) and stop for three-way acceptance.

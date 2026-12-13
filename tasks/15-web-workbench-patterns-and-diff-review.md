# 15: Web Menu ③ Multi-Skill Evolution Workbench, `@git-diff-view/react` Review & Audit Sampling (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed`, `13: Web Design System Shell, Multi-Skill Context, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.2, §5), `01_phase1_design/BWD_多Skill演进与分层分级评测增补设计.md`, `contracts/api.md` (§5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§8)

## What to Build
Implement Menu ③ `Skill 演进工作台` (`web/src/features/workbench/`), scoped cleanly by the selected `skill_id` and reusing `components/diff/GitDiffPanel.tsx` built in Ticket `13` (**zero schema changes**):
1. **Sub-tab 1 · 问题模式库（Pattern Library）**:
   - Scoped to the selected `skill_id` (plus explicit read-only `"all"` aggregate view displaying each pattern's `skill_id` badge — never averaging percentages across Skills; soft-merge strictly restricts source & target to the **same `skill_id`**);
   - Filterable table grouped/filtered by `primary_category`, displaying distinct status pills (`未见改善` vs `复发` vs `已解决`), 4-week occurrence trend sparkline backed by a **thin read-only `PatternView.weekly_trend: [{week_key, count, total, rate}]`** added in this ticket (4-week window anchored on latest analysis week, distinct-task numerator over per-`skill_id` valid non-force-majeure weekly denominator matching `occurrences_4w` & `contracts/api.md §5.1`, `rate: null` on 0 denominator, soft-merged patterns rolled up to survivor), priority score, and improvement layer;
   - Supports **Soft-Merge modal** (preserving old `pattern_id` for historical graph replay), ignore action (`PATCH /api/v1/workbench/patterns/{pattern_id}`), and deep-link jump **`/kb?node_ref=pat:PAT-...&snapshot_id=...`** to Menu ② graph.
2. **Sub-tab 2 · 待审建议（Pending Proposals — Split Evidence & Git Diff Workbench）**:
   - Displays each proposal's target `skill_id` (and originating `skill_id` for KB-only proposals);
   - Left pane: proposal's **frozen, authorization-filtered `evidence_cards[]`**, attribution summary, risk badge, S8a status pill (**highlighting `NEEDS_SPEC_REVIEW` with expandable impacted `behaviors.json / cases.json` clauses** and **Profile disposition-change banner listing `affected_eval_sample_ids` plus `policy_migrations[]` `(baseline_sample_version, candidate_sample_version)` & old/new expectations with confirm/reference controls**);
   - Right pane: shared `GitDiffPanel` showing unified/split Git Diff across Skill, enterprise configs, and KB repos;
   - Actions (requiring explicit `skill_id`): Approve (passing **`expected_diff_sha256` & `expected_s8a_receipt_id`** so concurrent edits / stale receipts yield `409`; `s8a_blocked` disabled), Edit & Approve (must pass S8a rerun), Reject, **「新建紧急热修复」** (`POST /api/v1/workbench/proposals`), and Trigger S8b Merged Verification button (**allowing multi-select ONLY within the same `skill_id`**, displaying merged approved `proposal_ids[]` and disabling S8b with clear hint if `skill.eval_dir IS NULL`).
3. **Sub-tab 3 · Skill 配置与依赖关系浏览器**:
   - **Skill Registry & Dependency Bindings Panel** (`GET /api/v1/skills`, `GET /api/v1/skills/{skill_id}` incl. visible `bindings[]`, `GET /api/v1/skills/{skill_id}/bindings`, `GET /api/v1/skills/resolve`, reviewer-only register/update/archive & binding CRUD): lists visible Skills (`supported_entry_scenarios`, standalone vs layered mode, `eval_dir` status, `access_scope`, `active`/`archived`), displays product/project/repo × entry bindings with explicit `repo > project > product > global` precedence explanation, and offers a quick「解析测试」lookup showing which Skill wins for a given `(entry_scenario, product, project, repo)`;
   - Read-only browser of the selected Skill's active `SKILL.md`, references, Classification Profile (highlighting disposition column), enterprise repair policy, and output spec, with a **「发起定向修订」** CTA wired to `POST /api/v1/workbench/proposals` (opening the newly returned `proposal_id` directly in Sub-tab 2).
4. **Sub-tab 4 · 归因抽检（Configurable Weekly Card Audit Queue）**:
   - Scoped to the selected `skill_id`; displays weekly sampled cards (configurable `BWD_WEEKLY_AUDIT_CAP` / `per_skill | global` cap badge + reused-fingerprint badge), side-by-side task evidence and attribution verdict, explicit grading criteria copy (**「归因与分类均准确才点准确，任一有误点有误并填原因」**), 1-click "归因准确 / 归因有误" review passing **`expected_analysis_digest`** (handling `409` cleanly by prompting refresh), and running accuracy gauge (`0` graded renders **「尚未抽检」**).

## Explicitly Out of Scope
- Do NOT add multi-role RBAC approval workflows (Phase 1 BWD team review only) or schema changes.

## Acceptance Criteria & Verification Scenarios
- [ ] Playwright spec **`web/e2e/15-web-workbench.spec.ts`** verifies: switching `SkillSelector` updates Pattern Library, Proposal Queue, Config Browser, and Audit Queue; Skill Registry & Dependency Binding resolver clearly displays `repo > project > product > global` precedence; pending proposal renders Shiki-highlighted Git Diff in Light & Dark mode, surfaces `NEEDS_SPEC_REVIEW` clauses, frozen authorized `evidence_cards[]`, and **Profile disposition-change banner + `affected_eval_sample_ids` + `policy_migrations[]`**.
- [ ] Manual proposal creation（「发起定向修订」&「新建紧急热修复」）, optimistic approval `409` counterexamples, same-Skill S8b merge (`proposal_ids[]` parity; cross-Skill selection blocked), `PatternView.weekly_trend` sparkline distinguishing opposite trends with equal sum `10` (`1,2,3,4` vs `4,3,2,1`), soft-merge (same-Skill succeeds; cross-Skill rejected), ignore (`PATCH`), `/kb?node_ref=pat:PAT-...` deep links, and audit grading (`expected_analysis_digest` `409` handling) all pass end-to-end.
- [ ] `make arch-check`, `make openapi`, `make test`, and `make web-verify` pass with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow** and zero schema diff.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/15-web-workbench/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `openapi.log`, `targeted.log`, `test.log`, `schema-zero-diff.log`, `web-verify.log` (raw `console.error=0 / pageerror=0 / 5xx=0 / overflow=0`).
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/15-web-workbench/`** *(follow `web/DESIGN_SYSTEM.md §5`)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Pattern Library scoped by Skill)
   - `03-interactive-proposal-diff-spec-review.png` (Split Git Diff + `NEEDS_SPEC_REVIEW` clause confirmation; Profile banner & Skill bindings asserted in Playwright)
   - `04-interactive-audit-sampling.png` (Weekly 15–20 attribution audit queue)
   - `05-empty-state.png` (real empty filter query result on Pattern Library, zero HTTP 500)
   - `06-embed-mode.png` (`/workbench?embed=1`)
3. Submit `15` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

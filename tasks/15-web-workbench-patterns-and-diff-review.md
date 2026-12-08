# 15: Web Menu ③ Evolution Workbench, `@git-diff-view/react` Review & Audit Sampling (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `11: Workbench Git Diff Proposals, Profile Sync Alerts & S8a/S8b Pre-Checks`, `13: Web Design System Shell, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.2, §5), `contracts/api.md` (§5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§8)

## What to Build
Implement Menu ③ `Skill 演进工作台` (`web/src/features/workbench/`), directly reusing `components/diff/GitDiffPanel.tsx` built in Ticket `13`:
1. **Sub-tab 1 · 问题模式库（Pattern Library）**:
   - Filterable table grouped/filtered by `primary_category`, displaying distinct status pills (`未见改善` vs `复发` vs `已解决`), 4-week occurrence trend sparkline, priority score, and improvement layer;
   - Supports **Soft-Merge modal** (explicitly noting old `pattern_id` is preserved for historical graph replay), ignore action (`PATCH /api/v1/workbench/patterns/{pattern_id}`), and deep-link jump to Menu ② graph centered on `PAT-*`.
2. **Sub-tab 2 · 待审建议（Pending Proposals — Split Evidence & Git Diff Workbench）**:
   - Left pane: linked multi-round evidence refs, attribution card summary, risk badge, S8a status pill (**highlighting `NEEDS_SPEC_REVIEW` with expandable impacted `behaviors.json / cases.json` clauses** and **Profile disposition-change banner listing affected eval samples for sync**);
   - Right pane: shared `GitDiffPanel` showing unified/split Git Diff across Skill, enterprise configs, and KB repos;
   - Actions: Approve, Edit & Approve, Reject, and Trigger S8b Merged Verification button.
3. **Sub-tab 3 · 企业配置与 Skill 浏览器**:
   - Read-only browser of active `SKILL.md`, references, Classification Profile (highlighting disposition column), enterprise repair policy, and output spec, with a "发起定向修订" CTA.
4. **Sub-tab 4 · 归因抽检（Weekly 15–20 Card Audit Queue）**:
   - Displays weekly sampled cards (fixed 15–20 cap badge + reused-fingerprint badge), side-by-side task evidence and attribution verdict, 1-click "归因准确 / 归因有误" review + running accuracy gauge.

## Explicitly Out of Scope
- Do NOT add multi-role RBAC approval workflows (Phase 1 BWD team review only).

## Acceptance Criteria & Verification Scenarios
- [ ] Pending proposal view renders Shiki-highlighted side-by-side Git Diff cleanly in Light & Dark mode, clearly surfaces `NEEDS_SPEC_REVIEW` impacted clauses, and shows linked eval samples on Profile disposition edits.
- [ ] Soft-merging two patterns, ignoring a pattern (`PATCH`), approving/rejecting a proposal, and grading an audit card all persist to backend.
- [ ] `make web-verify` + `make arch-check` pass with **0 console errors, 0 page errors, 0 HTTP 5xx**.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` full pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/15-web-workbench/`**:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Pattern Library)
   - `03-interactive-proposal-diff-spec-review.png` (Split Git Diff + `NEEDS_SPEC_REVIEW` clause list + Profile sync banner)
   - `04-interactive-audit-sampling.png` (Weekly 15–20 attribution audit queue)
   - `05-empty-state.png` (real empty filter query result on Pattern Library, zero HTTP 500)
   - `06-embed-mode.png` (`/workbench?embed=1`)
3. Submit `15` as `in_review` in this ticket and `tasks/STATUS.md` (with screenshot paths) and stop for three-way acceptance.

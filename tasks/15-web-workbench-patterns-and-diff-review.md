# 15: Web Menu ③ Multi-Skill Evolution Workbench, `@git-diff-view/react` Review & Audit Sampling (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed`, `13: Web Design System Shell, Multi-Skill Context, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `done`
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
- [x] Playwright spec **`web/e2e/15-web-workbench.spec.ts`** verifies: switching `SkillSelector` updates Pattern Library, Proposal Queue, Config Browser, and Audit Queue; Skill Registry & Dependency Binding resolver clearly displays `repo > project > product > global` precedence; pending proposal renders Shiki-highlighted Git Diff in Light & Dark mode, surfaces `NEEDS_SPEC_REVIEW` clauses, frozen authorized `evidence_cards[]`, and **Profile disposition-change banner + `affected_eval_sample_ids` + `policy_migrations[]`**.
- [x] Manual proposal creation（「发起定向修订」&「新建紧急热修复」）, optimistic approval `409` counterexamples, same-Skill S8b merge (`proposal_ids[]` parity; cross-Skill selection blocked), `PatternView.weekly_trend` sparkline distinguishing opposite trends with equal sum `10` (`1,2,3,4` vs `4,3,2,1`), soft-merge (same-Skill succeeds; cross-Skill rejected), ignore (`PATCH`), `/kb?node_ref=pat:PAT-...` deep links, and audit grading (`expected_analysis_digest` `409` handling) all pass end-to-end.
- [x] `make web-verify` includes [four real browser conflicts](../web/e2e/15-workbench-conflicts.spec.ts). Verify stale audit evidence, a competing proposal edit, a concurrent binding disable and a changed S8b baseline. Each must show the conflict, refresh and complete a successful retry with the latest state.
- [x] `make arch-check`, `make openapi`, the backend suite under AGENTS.md §5.1 and `make web-verify` pass with zero schema diff. Require **0 application or unexpected console errors, 0 page errors, 0 HTTP 5xx and 0 horizontal overflow** in every case. All positive flows and all six official screenshots require **0 raw console errors**. Each declared conflict requires exactly one verified native 409 resource log under [the design system §5](../web/DESIGN_SYSTEM.md#5-mandatory-playwright-visual--functional-verification).

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/15-web-workbench/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `openapi.log`, `targeted.log`, `test.log`, `schema-zero-diff.log`, `web-verify.log` (raw per-page counts, exact expected fetch and console events, and separate unexpected error counts). Negative tests may capture supplementary evidence only.
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/15-web-workbench/`** *(follow `web/DESIGN_SYSTEM.md §5`)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Pattern Library scoped by Skill)
   - `03-interactive-proposal-diff-spec-review.png` (Split Git Diff + `NEEDS_SPEC_REVIEW` clause confirmation; Profile banner & Skill bindings asserted in Playwright)
   - `04-interactive-audit-sampling.png` (Weekly 15–20 attribution audit queue)
   - `05-empty-state.png` (real empty filter query result on Pattern Library, zero HTTP 500)
   - `06-embed-mode.png` (`/workbench?embed=1`)
3. Submit `15` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

## 初次本地验收交付

2026-12-15，基线 `main@a08771b`。菜单 ③ 的四个子页、授权内的只读投影与生成契约已交付。数据库结构零改动。审核编辑经 S8a 复检后再确认采纳，绑定移除按契约停用并保留历史。

- `make arch-check`、`make openapi` 通过。专项 `make test PYTEST_ARGS='…'` 33 passed。按 AGENTS.md §5.1，`make test-affected` 全量回退覆盖 1,357 项，1,356 passed、1 skipped（可选 live iCode）、0 pytest warnings。
- `make web-verify` 50 passed。本票 11 项控制台错误、页面异常、HTTP 5xx 和横向溢出均为 0。过期摘要和回执由真实 API 拒绝，抽检冲突提示采用运行器渲染验证。未连接企业服务。
- [命令、原始日志及六张截图](../artifacts/acceptance/15-web-workbench/README.md) · [文件清单](../artifacts/acceptance/15-web-workbench/files.txt)。等待三方验收。

## 第 1 轮返工

2026-12-15，基线 `main@a08771b`。本地复测完成，保持 `in_review`，等待三方复验。

- P1-1　注册与更新在表单和 API 写入前校验运行配置，后端与 S8 共用校验规则。历史非法配置仍可读取、修正。验证了数字值被拒，改为字符串后定向修订成功。
- P1-2　编辑绑定仅提交变更字段和 `expected_updated_at`，服务端在写锁内核对时间戳。并发停用后旧表单返回 409，刷新再改仓库仍为停用，两次解析均回落到项目绑定。
- P1-3　已采纳且尚未通过 S8b 的建议支持重新审核、编辑和驳回。基线变更后可用原 Diff 重跑 S8a，重新采纳后完成 S8b。
- 移除抽检的静态 HTML 测试。`make web-workbench-conflicts` 独立验证抽检、采纳、绑定和 S8b 的真实页面冲突及刷新恢复，4 passed。每例恰好保留 1 条与请求匹配的 Chromium 原生 409 日志，共 4 条，非预期错误、页面异常、5xx 和横向溢出均为 0。暂不变更 AGENTS.md §6 与设计系统 §5，补充结果与正式验收分列。
- `make arch-check`、`make openapi` 通过，数据库结构零差异。专项 35 passed。`make test-affected` 触发全量回退，1,367 passed、1 skipped（未开启 live iCode）、0 pytest warnings。`make web-verify` 51 passed，本票 12 项及 6 张正式截图的控制台错误、页面异常、5xx 和横向溢出均为 0。
- [返工验证命令、原始日志和截图](../artifacts/acceptance/15-web-workbench/rework-1/README.md) · [冲突日志](../artifacts/acceptance/15-web-workbench/rework-1/conflicts.log) · [返工文件清单](../artifacts/acceptance/15-web-workbench/rework-1/files.txt)

## 第 2 轮返工 · 统一预期 HTTP 错误验收

2026-12-15，经确认统一 AGENTS.md §6、设计系统 §5 和本票验收要求。第 1 轮的独立冲突验证已并入 `make web-verify`。保持 `in_review`，等待三方复验。

- `make web-verify` 56 passed。本票 12 项常规页面、4 项真实 409 恢复和 1 项规则测试均通过。六张正式截图的原始控制台错误均为 0。全套 8 条原生资源日志（1 条 404、7 条 409）各自与预先声明的 fetch 精确匹配。非预期错误、页面异常、HTTP 5xx 和横向溢出均为 0。
- `make arch-check`、`make openapi` 通过，数据库结构零差异。业务代码和契约未改动，复核第 1 轮后端全量报告，未重复运行。
- [统一验收记录和截图](../artifacts/acceptance/15-web-workbench/rework-2/README.md) · [标准命令原始日志](../artifacts/acceptance/15-web-workbench/rework-2/web-verify.log) · [本轮文件清单](../artifacts/acceptance/15-web-workbench/rework-2/files.txt)

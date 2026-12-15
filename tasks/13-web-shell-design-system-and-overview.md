# 13: Web Design System Shell, Multi-Skill Context, `?embed=1`, Menu ① Overview & Menu ⑤ Task Audit (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed`, `12: Unified release_id Orchestrator, Multi-Skill Rollback, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md`, `docs/architecture.md` (§3), `01_phase1_design/BWD_多Skill演进与分层分级评测增补设计.md`, `contracts/api.md` (§2, §5)

## What to Build
Build the shared high-craft frontend foundation (`web/src/lib/`, `web/src/api/`, `web/src/components/`, `web/src/app/`) plus Menu ① and Menu ⑤ (keeping the exact 5-menu Shell — no separate admin portal):
1. **Design Tokens, Offline Tooling & Shared Core Components**:
   - `web/src/lib/tokens.css` matching every Light & Dark CSS token from `web/DESIGN_SYSTEM.md` (zero external CDN fonts; local CJK font fallback; commit updated `web/package.json` & `web/pnpm-lock.yaml`, honoring `BWD_CHROMIUM_EXECUTABLE`);
   - Wire `make web-verify` server lifecycle cleanly: auto-start/stop temporary backend API + Vite preview on isolated DB/ports overridable via `BWD_WEB_PORT`/`BWD_API_PORT` so parallel `/tmp` reviews never collide;
   - Typed OpenAPI client (`web/src/api/`) generated via `make openapi`, Vite same-origin proxy (covering `/api` and `/readyz` in **both `dev` and `preview`**), default/switchable demo caller identity (`X-BWD-User`) in local mock mode only, clearly distinguishing `403`/error states from real empty states (`HTTP 200`, `total=0`);
   - Shared `components/ui/`, `components/table/DataTable.tsx`, `components/charts/EChartBox.tsx`, `components/markdown/MarkdownViewer.tsx`, shared **`components/skill/SkillSelector.tsx`** (persisting `?skill_id=` / explicit aggregate mode in URL & React Query cache keys, respecting `GET /api/v1/skills` caller visibility; `"all"` is a reserved segment never colliding with any real Skill ID — allow explicit read-only aggregate mode ONLY on overview/audit/pattern statistics while requiring an explicit target `skill_id` for **Skill-scoped write actions**; global pure-KB releases in Menu ④ MUST always send `skill_id=null` and NEVER forward the URL's selected `skill_id`!), and **`components/diff/GitDiffPanel.tsx`** (`@git-diff-view/react` with explicitly bundled Shiki highlighter & language grammars incl. XML/local fallback for `pom.xml`, Split/Unified toggle, parsing `# repo <repo_id>` multi-repo headers and keying selection/cache by `(repo_id, path)`, verified offline with zero CDN calls).
2. **Unified 5-Menu Shell (`web/src/app/Shell.tsx`)**:
   - Collapsible sidebar with exact 5 menus (`总览与周报`, `知识与案例库`, `Skill 演进工作台`, `评测与发布中心`, `任务与证据审计`), slim 48px top bar: breadcrumb, shared **`SkillSelector`**, active `release_id` pill fetched from `GET /api/v1/releases/active` (reflecting active global KB snapshot + selected Skill's live release, deep-linking to **`/evaluation?tab=releases&release_id=<id>`**), Light/Dark toggle, and `MOCK MODE` badge driven strictly by **`/readyz` `mock_faults_enabled`** (never probing `/dev/mock-faults`, preserving `eval_fast_demo_mode` when switching Platform A fault mode);
   - Clean `?embed=1` mode hiding sidebar and top bar while preserving `16px` padding, route content, theme, scroll retention, drawers, and `embed=1` / `skill_id` params across interactions.
3. **Menu ① `总览与周报` (`features/overview/`)**:
   - Defaults to the **latest week with visible data** via `available_weeks[]`, responds to selected `skill_id` (plus explicit `"all"` aggregate overview that sums raw numerators & raw denominators across visible Skills on the **same UTC week** before dividing once — **never averaging per-Skill percentages**, returning `rate: null` on 0 denominator), displays compact KPI strip (exact numerator/denominator & `null` rate on 0 denominator), interactive category/release filter, round-tagged signal distribution chart, Top priority patterns card, and `release_id` comparison summary.
4. **Menu ⑤ `任务与证据审计` (`features/audit/`)**:
   - **Server-side** paginated (`limit`/`offset`, resetting offset when filters change) & filterable DataTable (`skill_id`, `entry_scenario` incl. `version_pipeline`, `product_id`, `release_id`, `case_source_type`, `outer_final_status`, `signal_tag` with `@round{k}`, `primary_category`) showing `skill_id` + `skill_version` + `skill_resolution_source`;
   - Right slide-over drawer showing full 4-layer detail (`healing_tasks` → `healing_rounds` → `round_attempts` / `round_classifications` → `mr_backfill_events` human Diff via `GitDiffPanel` fetching `artifact=human_net_diff` without `round_no` + rendered `analysis-fix.md` fetching `round_no + artifact=report` only when `report_missing=false` and `report` exists, with explicit 16 KiB truncation notice and plain-text fallback).

## Explicitly Out of Scope
- Do NOT implement Menu ②, ③, or ④ content yet (Tickets 14–16; render clean route placeholders).

## Acceptance Criteria & Verification Scenarios
- [x] `make arch-check` passes ESLint `boundaries` rules (zero cross-feature imports, zero hardcoded backend DTOs).
- [x] `make web-verify` (`tsc --noEmit`, `pnpm build`, Playwright **`web/e2e/13-web-shell-overview-audit.spec.ts`** against seeded backend API with `BWD_WEB_PORT`/`BWD_API_PORT` overridable) passes with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow at `1440×900`**, verifying: Skill switcher updates overview/audit query & URL param (respecting private Skill visibility), top-bar deep-link to `/evaluation?tab=releases&release_id=<id>`, multi-round/multi-tag overview accounting, `demo-alpha` drawer 4-layer alignment + `version_pipeline` task rendering, `> 16 KiB` truncation notice, real empty filter (`HTTP 200`, `total=0`), `403`/error vs empty separation, `mock_faults_enabled` & `eval_fast_demo_mode` retention, cold-cache offline `GitDiffPanel` multi-repo `pom.xml` rendering, and `/audit?embed=1` interactions.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/13-web-shell-overview-audit/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `web-verify.log` (showing raw `console.error=0 / pageerror=0 / 5xx=0 / overflow=0`).
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/13-web-shell-overview-audit/`** *(follow `web/DESIGN_SYSTEM.md §5`: no `page.route()` mocking on `01`–`06`; rework `before-*.png`/`after-*.png` in `rework-N/`; optional extreme states `mock-*.png` only)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Menu ① Overview with Skill selector)
   - `03-interactive-overview-filtered.png` (Menu ① Skill / category / release filtered state)
   - `04-interactive-audit-drawer.png` (Menu ⑤ with multi-round 4-layer task drawer + human Diff open)
   - `05-empty-state.png` (real empty filter query result on Menu ⑤, zero HTTP 500)
   - `06-embed-mode.png` (`/overview?embed=1`)
3. Submit `13` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

## Local verification · 2026-12-14

基线 `main@81004ca`。已完成共享外壳、组件、菜单 ① 和 ⑤，菜单 ②③④ 仅为占位。
`make openapi` 生成物零差异，`make arch-check` 通过，`make web-verify` 的 13 项 Playwright 验证通过，6 张 1440×900 实图已复核。
[验收说明与实跑命令](../artifacts/acceptance/13-web-shell-overview-audit/README.md) · [改动清单](../artifacts/acceptance/13-web-shell-overview-audit/files.txt) · [浏览器日志](../artifacts/acceptance/13-web-shell-overview-audit/web-verify.log)

## 第 1 轮返工 · 2026-12-14

状态保持 `in_review`，等待三方复验。基于 `main@81004ca` 的原待验收工作区，未提交 Git。

- P1-1 由 Collector 提供统一主分类 SQL 表达式，周报与服务端审计共用。W46「分类待定 + rel-002」下钻 6/6，跨轮旧分类 1/1，分页前完成筛选。
- P1-2 和 P1-3 按 hunk 新旧行数拆分普通与跨仓 Diff，分别验证 3 和 4 个文件。无仓库头时通过归档对象和人工修改清单确定实际仓库。
- P1-4 日期筛选独占一行，在线发布截断展示且保留完整深链，新增文本、盒模型、重叠和可点击区域断言。
- 先红灯后修复。定向 28 passed。`make arch-check` 通过，`make openapi` 两份生成物零差异，`make web-verify` 20 passed，35 次控件检查无违规，四项运行计数均为 0。`make test-parallel` 1,329 passed、1 skipped、0 warnings，1,330 节点零漏项和重复，清理通过。

[返工说明与命令](../artifacts/acceptance/13-web-shell-overview-audit/rework-1/README.md) · [改动清单](../artifacts/acceptance/13-web-shell-overview-audit/rework-1/files.txt) · [先行失败](../artifacts/acceptance/13-web-shell-overview-audit/rework-1/red.log) · [全量复算](../artifacts/acceptance/13-web-shell-overview-audit/rework-1/parallel-summary.log)

## 第 2 轮收口 · 2026-12-14

基于 `main@81004ca` 的第 1 轮待验收工作区，保持 `in_review`。本轮仅修复前端 Git 路径解析与纯权限预览，未改动后端、契约、迁移或既有测试。

- `diff --git`、`---` 和 `+++` 共用 Git 引号路径解码。选择器与复制按钮使用解码后去除 Git 前缀的路径，纯权限预览保留旧、新模式。
- 先补 2 项失败回归。真实 Git 混合补丁修复前仅列出 2 项，修复后 `notes.txt`、`构建.sh`、`配置.yaml` 全部可选、逐项复制一致。验证了权限预览、YAML 高亮和文件内容隔离。
- `make arch-check` 通过，`make web-verify` 22 passed，console.error、pageerror、HTTP 5xx、overflow 均为 0，38 次控件检查无违规。已复核 2 组对照和 6 张标准实图。

[第 2 轮说明及实跑命令](../artifacts/acceptance/13-web-shell-overview-audit/rework-2/README.md) · [清单](../artifacts/acceptance/13-web-shell-overview-audit/rework-2/files.txt) · [先行失败](../artifacts/acceptance/13-web-shell-overview-audit/rework-2/red.log) · [架构检查](../artifacts/acceptance/13-web-shell-overview-audit/rework-2/arch-check.log) · [前端验收](../artifacts/acceptance/13-web-shell-overview-audit/rework-2/web-verify.log)

## 第 3 轮收口 · 2026-12-15

基于 `main@81004ca` 第 2 轮工作区，保持 `in_review`，等待签收。仅改动前端 Diff 组件、解析器及对应测试。

- P1-1 按实际仓库和路径聚合，保留各段原始顺序与独立行号。真实 Git 将 `gradlew` 从符号链接替换为可执行脚本，选择器由两项变为一项，单栏与分栏均可见旧链接、两种文件模式和新增脚本。
- P1-2 未加引号时优先匹配两侧完全一致的路径，重命名和复制优先采用明确的目标字段。仅改权限的 `module b/build.sh` 显示与剪贴板回读均准确。
- 新增 2 项先红后绿。`make arch-check` 通过，`make web-verify` 24 passed，console.error、pageerror、HTTP 5xx、overflow 均为 0，42 次控件检查无违规。2 组前后图已复核，6 张标准实图与第 2 轮 SHA-256 一致。

[本轮证据与实跑命令](../artifacts/acceptance/13-web-shell-overview-audit/rework-3/README.md) · [文件清单](../artifacts/acceptance/13-web-shell-overview-audit/rework-3/files.txt) · [红灯](../artifacts/acceptance/13-web-shell-overview-audit/rework-3/red.log) · [架构检查](../artifacts/acceptance/13-web-shell-overview-audit/rework-3/arch-check.log) · [前端验收](../artifacts/acceptance/13-web-shell-overview-audit/rework-3/web-verify.log)

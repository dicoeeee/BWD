# 13: Web Design System Shell, Multi-Skill Context, `?embed=1`, Menu ① Overview & Menu ⑤ Task Audit (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed`, `12: Unified release_id Orchestrator, Multi-Skill Rollback, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`
- **Status**: `ready-for-agent`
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
- [ ] `make arch-check` passes ESLint `boundaries` rules (zero cross-feature imports, zero hardcoded backend DTOs).
- [ ] `make web-verify` (`tsc --noEmit`, `pnpm build`, Playwright **`web/e2e/13-web-shell-overview-audit.spec.ts`** against seeded backend API with `BWD_WEB_PORT`/`BWD_API_PORT` overridable) passes with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow at `1440×900`**, verifying: Skill switcher updates overview/audit query & URL param (respecting private Skill visibility), top-bar deep-link to `/evaluation?tab=releases&release_id=<id>`, multi-round/multi-tag overview accounting, `demo-alpha` drawer 4-layer alignment + `version_pipeline` task rendering, `> 16 KiB` truncation notice, real empty filter (`HTTP 200`, `total=0`), `403`/error vs empty separation, `mock_faults_enabled` & `eval_fast_demo_mode` retention, cold-cache offline `GitDiffPanel` multi-repo `pom.xml` rendering, and `/audit?embed=1` interactions.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/13-web-shell-overview-audit/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `web-verify.log` (showing raw `console.error=0 / pageerror=0 / 5xx=0 / overflow=0`).
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/13-web-shell-overview-audit/`** *(follow `web/DESIGN_SYSTEM.md §5`: no `page.route()` mocking on `01`–`06`; rework `before-*.png`/`after-*.png` in `rework-N/`; optional extreme states `mock-*.png` only)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Menu ① Overview with Skill selector)
   - `03-interactive-overview-filtered.png` (Menu ① Skill / category / release filtered state)
   - `04-interactive-audit-drawer.png` (Menu ⑤ with multi-round 4-layer task drawer + human Diff open)
   - `05-empty-state.png` (real empty filter query result on Menu ⑤, zero HTTP 500)
   - `06-embed-mode.png` (`/overview?embed=1`)
3. Submit `13` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

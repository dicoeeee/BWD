# 13: Web Design System Shell, `?embed=1`, Menu ① Overview & Menu ⑤ Task Audit (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `10: Workbench Attribution Cards, Fingerprint Reuse & Scheme-3 Pattern Library`, `12: Unified release_id Orchestrator, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md`, `docs/architecture.md` (§3), `contracts/api.md` (§2, §5)

## What to Build
Build the shared high-craft frontend foundation (`web/src/lib/`, `web/src/api/`, `web/src/components/`, `web/src/app/`) plus Menu ① and Menu ⑤:
1. **Design Tokens & Shared Core Components**:
   - `web/src/lib/tokens.css` matching every Light & Dark CSS token from `web/DESIGN_SYSTEM.md` (zero external CDN fonts);
   - Typed OpenAPI client (`web/src/api/`) generated via `make openapi` (`openapi-typescript` + `@tanstack/react-query`);
   - Shared `components/ui/` (`shadcn/ui` primitives), `components/table/DataTable.tsx` (`@tanstack/react-table`), `components/charts/EChartBox.tsx` (shared light/dark ECharts theme), `components/markdown/MarkdownViewer.tsx`, and **`components/diff/GitDiffPanel.tsx`** (`@git-diff-view/react` with **explicitly bundled Shiki highlighter & language grammars** synced to Light/Dark theme, Split/Unified toggle — ready for immediate reuse in Tickets `14` & `15`, verified offline with zero CDN calls!).
2. **Unified 5-Menu Shell (`web/src/app/Shell.tsx`)**:
   - Collapsible sidebar with exact 5 menus (`总览与周报`, `知识与案例库`, `Skill 演进工作台`, `评测与发布中心`, `任务与证据审计`), slim 48px top bar (breadcrumb, active `release_id` pill fetched from `GET /api/v1/releases/active`, Light/Dark toggle, `MOCK MODE` badge from `/readyz` that opens a compact **Demo Scenario Popover** wired to `/api/v1/dev/mock-faults` for live Platform A fault-mode switching — hidden when not in mock mode);
   - Clean `?embed=1` mode hiding sidebar and top bar while preserving route content and drawers.
3. **Menu ① `总览与周报` (`features/overview/`)**:
   - Compact KPI strip (weekly tasks, clean pass rate, round-1 outer-fail count, excluded infra count), interactive category/release filter, round-tagged signal distribution chart by primary category, Top priority patterns card, and `release_id` comparison summary.
4. **Menu ⑤ `任务与证据审计` (`features/audit/`)**:
   - Filterable DataTable (`product_id`, `release_id`, `case_source_type`, `outer_final_status`, `signal_tag`, `primary_category`) with `tabular-nums` & monospace IDs;
   - Right slide-over drawer showing full 4-layer detail (`healing_tasks` → `healing_rounds` timeline with round-scoped badges & missing-report badge → `round_attempts` / `round_classifications` → `mr_backfill_events` human Diff tab using `GitDiffPanel` + rendered `analysis-fix.md`).

## Explicitly Out of Scope
- Do NOT implement Menu ②, ③, or ④ content yet (Tickets 14–16; render clean route placeholders).

## Acceptance Criteria & Verification Scenarios
- [ ] `make arch-check` passes ESLint `boundaries` rules (zero cross-feature imports, zero hardcoded backend DTOs).
- [ ] `make web-verify` (`tsc --noEmit`, `pnpm build`, Playwright `web/e2e/13-shell-overview-audit.spec.ts`) passes with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow at `1440×900`**.
- [ ] All ECharts canvases render with non-zero bounding boxes; `GitDiffPanel` renders Shiki-highlighted Diff cleanly offline inside the Audit drawer; `?embed=1` hides sidebar & top bar.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` full pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/13-web-shell-overview-audit/`**:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Menu ① Overview)
   - `03-interactive-overview-filtered.png` (Menu ① filtered chart / release switch state)
   - `04-interactive-audit-drawer.png` (Menu ⑤ with multi-round 4-layer task drawer + human Diff open)
   - `05-empty-state.png` (real empty filter query result on Menu ⑤, zero HTTP 500)
   - `06-embed-mode.png` (`/overview?embed=1`)
3. Update `tasks/STATUS.md` marking `13` as `done` with screenshot paths.

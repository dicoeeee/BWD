# 13: Web Design System Shell, `?embed=1`, Menu ① Overview & Menu ⑤ Task Audit (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `10: Workbench Attribution Cards, Fingerprint Reuse & Scheme-3 Pattern Library`, `12: Unified release_id Orchestrator, PENDING_MANUAL_CONFIRM, Live Stats & ANTI-04`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md`, `docs/architecture.md` (§3), `contracts/api.md` (§2, §5)

## What to Build
Build the shared high-craft frontend foundation (`web/src/lib/`, `web/src/api/`, `web/src/components/`, `web/src/app/`) plus Menu ① and Menu ⑤:
1. **Design Tokens & Shared Core Components**:
   - `web/src/lib/tokens.css` matching every Light & Dark CSS token from `web/DESIGN_SYSTEM.md` (zero external CDN fonts);
   - Typed OpenAPI client (`web/src/api/`) generated via `make openapi` (`openapi-typescript` + `@tanstack/react-query`), Vite same-origin proxy (covering `/api` and `/readyz` in **both `dev` and `preview`**) or configurable base URL; in **local mock mode only**, provide default/switchable demo caller identity (`X-BWD-User`), passing through trusted identity in enterprise mode; clearly distinguish `403`/error states from real empty states (`HTTP 200` with `total=0`);
   - Shared `components/ui/` (`shadcn/ui` primitives), `components/table/DataTable.tsx` (`@tanstack/react-table`), `components/charts/EChartBox.tsx` (shared light/dark ECharts theme), `components/markdown/MarkdownViewer.tsx`, and **`components/diff/GitDiffPanel.tsx`** (`@git-diff-view/react` with **explicitly bundled Shiki highlighter & language grammars incl. XML or explicit local fallback for `pom.xml`** synced to Light/Dark theme, Split/Unified toggle — **parsing `# repo <repo_id>` multi-repo headers [compatible with unmarked single-repo Diffs] and keying file list, selection, and highlight cache by `(repo_id, path)`** — ready for immediate reuse in Tickets `14` & `15`, verified offline with zero CDN calls!).
2. **Unified 5-Menu Shell (`web/src/app/Shell.tsx`)**:
   - Collapsible sidebar with exact 5 menus (`总览与周报`, `知识与案例库`, `Skill 演进工作台`, `评测与发布中心`, `任务与证据审计`), slim 48px top bar (breadcrumb, active `release_id` pill fetched from `GET /api/v1/releases/active` linking to the agreed Menu ④ placeholder route for Ticket `16`, Light/Dark toggle, `MOCK MODE` badge driven strictly by **`/readyz` `mock_faults_enabled`** [never probing `/dev/mock-faults` to avoid `404` console errors; respecting non-reviewer write restrictions and preserving `eval_fast_demo_mode` when switching Platform A fault mode] — hidden when `mock_faults_enabled` is false);
   - Clean `?embed=1` mode hiding sidebar and top bar while preserving `16px` padding, route content, theme, scroll retention, drawers, and `embed=1` param across interactions.
3. **Menu ① `总览与周报` (`features/overview/`)**:
   - Defaults to the **latest week with visible data** via `available_weeks[]` and explicitly shows the active `week_key` (so fixed seeded weeks never open blank); compact KPI strip (weekly tasks, clean pass rate, round-1 outer-fail count, excluded infra count with exact numerator/denominator and `null`/zero-denominator display), interactive category/release filter, round-tagged signal distribution chart by primary category, Top priority patterns card, and `release_id` comparison summary.
4. **Menu ⑤ `任务与证据审计` (`features/audit/`)**:
   - **Server-side** paginated (`limit`/`offset`, resetting offset when filters change) & filterable DataTable (`product_id`, `release_id`, `case_source_type`, `outer_final_status`, `signal_tag` preserving Ticket `05` exact-match contract with `@round{k}` options, `primary_category`) with `tabular-nums` & monospace IDs;
   - Right slide-over drawer showing full 4-layer detail (`healing_tasks` → `healing_rounds` timeline with round-scoped badges & missing-report badge → `round_attempts` matched by `invocation_id` / `round_classifications` matched by `(round_no, failure_object_idx)` → `mr_backfill_events` human Diff tab fetching `artifact=human_net_diff` **without** `round_no` using `GitDiffPanel` + rendered `analysis-fix.md` fetching `round_no + artifact=report` **only when `report_missing` is false and a `report` key exists**, clearing previous round text on switch); surface explicit truncation notice when the 16 KiB preview has `truncated=true` and safely fall back to monospace plain text on parse error (no full-download endpoint in Phase 1).

## Explicitly Out of Scope
- Do NOT implement Menu ②, ③, or ④ content yet (Tickets 14–16; render clean route placeholders).

## Acceptance Criteria & Verification Scenarios
- [ ] `make arch-check` passes ESLint `boundaries` rules (zero cross-feature imports, zero hardcoded backend DTOs).
- [ ] `make web-verify` (`tsc --noEmit`, `pnpm build`, Playwright `web/e2e/13-shell-overview-audit.spec.ts` against a ready seeded backend API, keeping `BWD_WEB_PORT`/`BWD_API_PORT` overridable for parallel review) passes with **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow at `1440×900`**, asserting real API success, multi-round/multi-tag overview accounting & filtered counts, `demo-alpha` drawer attempt/classification alignment, `> 16 KiB` preview truncation notice, `HTTP 200` + `total=0` on real empty filter state, `403`/error vs empty state separation, mixed-mode `mock_faults_enabled` & `eval_fast_demo_mode` retention, and `/audit?embed=1` interactions (filtering, drawer open/close, `16px` padding, theme, scroll retention, preserving `embed=1`).
- [ ] All ECharts canvases render with non-zero bounding boxes; under **cold cache against built output blocking all external network requests**, `GitDiffPanel` renders Shiki-highlighted Diff cleanly offline (including two repos sharing `pom.xml` jumping/rendering independently in Split & Unified views); `?embed=1` hides sidebar & top bar.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` full pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/13-web-shell-overview-audit/`** *(captured against real local backend + seeded DB — follow `web/DESIGN_SYSTEM.md §5`: no `page.route()` mocking on `01`–`06`; put rework `before-*.png` vs `after-*.png` in `rework-N/`; optional simulated extreme states named `mock-*.png` only)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, Menu ① Overview)
   - `03-interactive-overview-filtered.png` (Menu ① filtered chart / release switch state)
   - `04-interactive-audit-drawer.png` (Menu ⑤ with multi-round 4-layer task drawer + human Diff open)
   - `05-empty-state.png` (real empty filter query result on Menu ⑤, zero HTTP 500)
   - `06-embed-mode.png` (`/overview?embed=1`)
3. Submit `13` as `in_review` in this ticket and `tasks/STATUS.md` (with screenshot paths) and stop for three-way acceptance.

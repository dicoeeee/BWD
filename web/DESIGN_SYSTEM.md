# BWD Frontend Design System & Visual Acceptance Spec (`web/DESIGN_SYSTEM.md`)

> Authoritative visual, interaction, and Playwright verification standard for every page in `web/`. Follow this strictly so all 5 top-level menus feel designed by one cohesive product team.

## 1. Visual Direction & Craft Principles

- **Reference Aesthetic**: Linear / Vercel / Supabase restrained high-craft developer workbench.
  - Low-noise neutral surfaces, crisp 1px hairline borders, generous whitespace around dense data tables, zero heavy drop shadows, zero glossy gradients, zero 2018-style saturated blue admin banners.
  - **Light mode default** + **1-click Dark mode toggle** persisted in `localStorage` (`data-theme="light|dark"`).
- **Zero External CDN Dependencies (Air-Gapped Friendly)**:
  - Never load Google Fonts or external icon CDNs.
  - Pin exact Node 22 LTS, `pnpm`, and Vite 6 patch versions in `web/package.json` (`engines` / `packageManager`); confirm enterprise browsers meet Tailwind CSS v4 minimums (Chrome 111+ / Edge 111+ / Safari 16.4+ / Firefox 128+).
  - Linux CI / Docker Playwright test images MUST include matching Playwright Chromium binaries, OS shared libraries, and CJK fonts (`Noto Sans CJK SC` or `WenQuanYi Micro Hei`) so Chinese text in screenshots never renders as missing-glyph tofu boxes (`□□□`).
  - Sans font stack: `"Inter", "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif` (bundle Inter woff2 locally or use system fallback).
  - Monospace stack (mandatory for `release_id`, `snapshot_id`, `tree_sha256`, `commit_sha`, `healing_task_id`, `error_fingerprint`, file paths, logs, Diffs): `"JetBrains Mono", "SFMono-Regular", Menlo, Consolas, monospace`.
  - Numeric alignment: always apply `tabular-nums` on KPI cards, tables, pass rates, token counts, and durations.

---

## 2. Design Tokens (`web/src/lib/tokens.css`)

Codex must implement these exact CSS variables and consume them via Tailwind CSS v4 `@theme` — never hardcode random hex colors in feature pages.

| Token | Light Mode | Dark Mode | Usage |
|---|---|---|---|
| `--bg-canvas` | `#F8F9FB` | `#0B0D12` | Page background canvas |
| `--bg-surface` | `#FFFFFF` | `#12151D` | Cards, tables, drawers, popovers |
| `--bg-subtle` | `#F1F3F7` | `#1A1F2B` | Table headers, secondary panels, code headers |
| `--border-subtle` | `#E4E7EE` | `#232938` | Default 1px structural borders |
| `--border-strong` | `#CFD5E2` | `#333C52` | Active / focused inputs & selected cards |
| `--text-primary` | `#111827` | `#F3F5F9` | Headings, key metrics, body text |
| `--text-secondary` | `#4B5565` | `#9BA3B4` | Secondary labels, timestamps, hints |
| `--text-muted` | `#7A8599` | `#697389` | Placeholders, empty-state captions |
| `--accent-brand` | `#2563EB` | `#3B82F6` | Primary CTA button, active nav indicator |
| `--status-pass` | `#059669` (bg `#ECFDF5`) | `#34D399` (bg `#064E3B59`) | `PASS`, `success`, `published`, `已解决` |
| `--status-warn` | `#D97706` (bg `#FFFBEB`) | `#FBBF24` (bg `#78350F59`) | `PENDING_REVIEW`, `PENDING_MANUAL_CONFIRM`, `NEEDS_SPEC_REVIEW`, `needs_review`, `rule_triggered` |
| `--status-danger` | `#DC2626` (bg `#FEF2F2`) | `#F87171` (bg `#7F1D1D59`) | `BLOCK`, `failed`, `confirmed_violation`, `CONFLICTS_WITH`, `复发` |
| `--status-neutral` | `#475569` (bg `#F1F5F9`) | `#94A3B8` (bg `#1E293B`) | `INCONCLUSIVE`, `skip`, `deprecated`, `not_applicable` |
| `--status-info` | `#0284C7` (bg `#F0F9FF`) | `#38BDF8` (bg `#0C4A6E59`) | `candidate`, `策略迁移验收`, `info` badges |

---

## 3. Unified Shell & 5 Top-Level Menus

Every route renders inside `web/src/app/Shell.tsx`:
- **Left collapsible sidebar (`228px` expanded / `60px` icon-only)** with exact 5 menus:
  1. `总览与周报` (`/overview`)
  2. `知识与案例库` (`/kb`, sub-tabs: 检索与图谱 / Wiki 迁移审校)
  3. `Skill 演进工作台` (`/workbench`, sub-tabs: 问题模式库 / 待审建议 / 企业配置浏览 / 归因抽检)
  4. `评测与发布中心` (`/evaluation`, sub-tabs: 对比评测与门禁 / 评测集管理 / 发布与回滚记录)
  5. `任务与证据审计` (`/audit`)
- **Slim top bar (`48px`)**: current breadcrumb, shared `SkillSelector` (using explicit read-only `"all"` aggregate mode on overview/audit/pattern statistics — `"all"` is a reserved Skill ID that never collides with a real Skill, and any `"all"` aggregate KPI MUST sum raw numerators and raw denominators across visible Skills on the same UTC week before dividing once, never averaging percentages; Skill-scoped write actions require an explicit `skill_id` while pure-KB releases always send `skill_id=null`), active `release_id` pill (clickable jump to release detail / Menu ④ route), theme toggle (`Light/Dark`), and global environment badge (`MOCK MODE` amber pill shown strictly when `/readyz` reports `mock_faults_enabled: true` — clicking it opens a compact **Demo Scenario Popover** bound to `/api/v1/dev/mock-faults` so presenters can toggle Platform A fault modes live for `PENDING_MANUAL_CONFIRM` demos without clobbering `eval_fast_demo_mode`; hidden completely when `mock_faults_enabled` is false).
- **`?embed=1` Mode**: When URL search param `embed=1` is present, hide sidebar and top bar cleanly, keep full page padding (`16px`), drawer interactions, and theme tokens intact.
- **Standard Page Skeleton**:
  1. Page Header (title + 1-line subtitle + right-aligned primary actions)
  2. Optional Compact KPI Strip (3–5 single-row metric cards, `tabular-nums`)
  3. Filter / Toolbar Strip (search + tag pills + view switches)
  4. Main Workspace (Table / Split Diff / Graph Canvas) + Right Slide-Over Drawer (`560px–680px`) for detail drill-down without losing list scroll state.

---

## 4. Specialized Component Visual Standards

### 4.1 AntV G6 v5 Knowledge Graph (`web/src/components/graph/KnowledgeGraph.tsx`)
Encapsulate `@antv/g6` behind a single clean React component taking `{ nodes, edges, centerNodeId, layoutMode, theme, onNodeClick, onNodeDoubleClick, onEdgeClick }`:
- **Graph Aesthetic (Modern Knowledge Graph — NOT boxy flowcharts)**:
  - Smooth circular/pill nodes with subtle outer halo on hover/selection and clear Chinese labels (`12px`, truncated gracefully with full tooltip); center seed node renders `1.35x` larger with crisp accent ring.
  - **7-Node-Type Muted Palette**:
    - `Case`: Indigo `#4F46E5`
    - `Knowledge`: Teal `#0D9488`
    - `Pitfall`: Rose `#E11D48` (with subtle warning badge)
    - `ProblemPattern`: Amber `#D97706`
    - `Category`: Slate `#64748B`
    - `TechEntity`: Sky `#0284C7`
    - `ScopeNode`: Violet `#7C3AED`
  - **Public vs Product Repo Grouping (G6 v5 `Combo`)**: Wrap nodes by `repo_id` into translucent dashed rounded Combo containers (`bwd-kb-shared` vs `bwd-kb-<product>`) with subtle top-left corner label.
  - **8 Closed Edge Types**: Curved quadratic/arc edges (auto-offset parallel edges so multiple relations between two nodes never overlap), crisp small pill edge labels (`10px`, matching canvas background mask). `CONFLICTS_WITH` renders dashed crimson (`#DC2626`); `SUPERSEDES` renders dashed amber; `HAS_PITFALL` renders rose.
  - **Mandatory Implementation Guardrails (Prevent Empty/Duplicate Canvas & Node Collisions)**:
    - **Globally Unique Node IDs**: every G6 node `id` MUST be the full canonical `node_ref` (e.g. `bwd-kb-shared:CASE-0001`, `bwd-kb-alpha:CASE-0001`, `pat:PAT-001`, `vocab:tech:maven:3.8+`) — NEVER bare `CASE-0001`, which silently merges same-ID nodes from different repos;
    - **React 19 StrictMode Lifecycle Safety**: instantiate and explicitly `graph.destroy()` inside `useEffect` cleanup (guarding async `render()` with an aborted/disposed flag) per official AntV G6 v5 React guidance so StrictMode double-mount and theme toggling NEVER leave duplicate canvases.
  - **Mandatory Interactions (Dispatched Strictly by Node Type)**:
    - Single-click node → highlight 1-hop neighborhood + open right slide-over detail drawer dispatched by `node_type`:
      - `case | knowledge | pitfall`: render dual-view Markdown detail + 1-hop inline pitfalls;
      - `problem_pattern`: render pattern summary card (title, status, occurrence count) + deep-link button to Menu ③ Workbench;
      - `category | tech_entity | scope`: render controlled vocabulary metadata card (name, aliases, parent ID, attributes);
    - Double-click node → invoke `onNodeDoubleClick` to expand next hop (up to 2 hops) seamlessly;
    - Click edge → open floating property popover showing `edge_type`, declaration file (`file_path` / `cross_links.yaml`), `blob_sha`, and properties;
    - Top-right mini floating toolbar: Fit View, Zoom +/-, Layout switch (`Force 力导向` default for v1.0 / `Dagre 层次` preview), Node-Type Legend filter.

### 4.2 Git Diff Viewer (`web/src/components/diff/GitDiffPanel.tsx` — Built in Ticket 13, Reused in 14 & 15)
- Powered by `@git-diff-view/react` with **explicitly bundled Shiki highlighter & language grammars** (Markdown, YAML, JSON, XML [for `pom.xml`, or explicit local plain-text fallback], Java, Python, C/C++, Shell, Diff) for offline air-gapped builds, synchronized to Light/Dark theme.
- Always provide toolbar toggle for **Split（分栏） / Unified（单栏）**, file jump list for multi-file diffs, and copy-path button.

### 4.3 ECharts Wrapper (`web/src/components/charts/EChartBox.tsx`)
- Single shared ECharts light/dark minimalist theme (`grid` hairline borders `#E4E7EE/#232938`, no gaudy 3D effects, rounded 4px bar corners, smooth tooltip with `tabular-nums`, responsive `ResizeObserver`).
- Used for weekly signal trends, 2-week live observation charts, and the `Language × Category × Difficulty` eval coverage heatmap.

---

## 5. Mandatory Playwright Visual & Functional Verification

Every frontend ticket (`13`–`16`) must include a Playwright spec under `web/e2e/<ticket-slug>.spec.ts` (matching the ticket's deliverable folder name) executed by `make web-verify`:

1. **Hard Runtime Assertions (Fail the build on any violation)**:
   - Application and unexpected console errors must always be zero. Require zero raw `console.error` events and zero browser HTTP 4xx responses on every page without an explicit negative declaration, including all six official screenshots. Use the shared `capture` helper for official screenshots. A page that declares an expected failure cannot supply an official screenshot, in either order.
   - **Expected HTTP errors** are declared per negative test in a default `*.spec.ts` run by `make web-verify`. Before the triggering action, call `nativeError(page, method, path, status)` once, with the exact path and query on the configured origin and an expected status of 404 or 409. Await the response. Use browser-native fetch against the real backend. Never intercept the business response, suppress listener events or allow a status code globally.
   - Preserve raw counts and log the response and console event. Match exactly one failed fetch by method, full URL and status, and exactly one Chromium resource log by that URL, exact native status text and zero arguments. Missing, extra, repeated or mismatched events fail verification. Assert the visible business result. For conflicts, exercise the available refresh or recovery action and verify the resulting state, including a successful retry when the workflow requires it.
   - Required coverage includes the unlinked PAT graph POST (404), competing item PUTs with explicit and default snapshots (409), concurrent Wiki decision POST (409), and the workbench audit grade POST, proposal review POST, binding PATCH and S8b verification POST (409 each). Each case must satisfy the same rules above.
   - `pageerror` (uncaught exceptions) count === `0`
   - Network responses with HTTP status `>= 500` count === `0` (preserve raw listener counts without suppressing errors)
   - Horizontal overflow === `0` in every case, including negative interactions.
   - All visible charts / AntV G6 canvases have non-zero bounding box (`width > 100 && height > 100`); for G6 graphs, explicitly wait for layout settle & `document.fonts.ready`, assert rendered node count > 0 (including two same-ID nodes across shared & product repos), assert clicking a specific edge displays its declaration file, and assert only 1 main canvas exists after toggling Light ↔ Dark themes.
2. **Mandatory 6 Screenshot Deliverables** (every frontend ticket `13`–`16` saves **6 PNGs** under `artifacts/acceptance/<ticket-slug>/` using the exact slot prefix `01`–`06` and descriptive filename defined in that ticket — **MUST be captured against the real local backend + seeded database; `page.route()` tampering with business responses is strictly forbidden for `01`–`06`**):
   - `01-main-light.png` (`1440×900`, Light mode, seeded realistic data)
   - `02-main-dark.png` (`1440×900`, Dark mode)
   - `03-interactive-<state1>.png` (key interactive state #1 specified by the ticket)
   - `04-interactive-<state2>.png` (key interactive state #2 specified by the ticket)
   - `05-empty-state.png` (real empty filter/query result proving graceful empty state without triggering HTTP 500)
   - `06-embed-mode.png` (`?embed=1` verifying sidebar & top bar hidden while main workspace renders cleanly)
3. **Rework / Bug-Fix & Optional Extreme-State Screenshots**:
   - **Rework / UI bug fixes**: save **`before-*.png` vs `after-*.png`** comparison pairs under `artifacts/acceptance/<ticket-slug>/rework-N/`.
   - **Optional simulated API states**: Playwright route mocking may be used ONLY for hard-to-trigger extreme UI states (e.g., `403`, `409` conflict, `500`/offline error, loading skeleton, extreme text overflow, or zero-denominator views); save strictly under **`mock-*.png`**, explicitly label `"simulated API response — UI presentation only"` in `README.md`, and **NEVER substitute for `01`–`06` real-backend screenshots**.
4. **Self-Review Requirement**: Codex must verify layout bounding boxes, zero horizontal overflow at `1440×900`, and inspect generated screenshots before marking the ticket `in_review` for 3-way acceptance.

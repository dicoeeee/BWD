# 14: Web Menu ② Knowledge Search, AntV G6 v5 Subgraph Explorer & Wiki Migration (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `07: KB 5-Filter Retrieval, Local Embed/Rerank, Dual Toolbox CLI/MCP & ANTI-03`, `13: Web Design System Shell, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.1, §4.2, §5), `contracts/api.md` (§3), `01_phase1_design/BWD_知识库与案例库存储展示设计方案.md` (§6)

## What to Build
Implement Menu ② `知识与案例库` (`web/src/features/kb/`) and the reusable AntV G6 v5 graph wrapper (`web/src/components/graph/KnowledgeGraph.tsx`). **(Recommended sequential sub-steps for clean 1–2 session delivery: Sub-step A = AntV G6 v5 Graph Wrapper, KB Search & Dual-View Detail with Historical Diff; Sub-step B = Product-Batched Wiki Migration & 3-Column Conflict Studio)**:
1. **Sub-step A · Encapsulated AntV G6 v5 Knowledge Graph + Human Search & Dual-View Detail**:
   - **`components/graph/KnowledgeGraph.tsx`** (sole file importing `@antv/g6`): consumes plain `{ nodes, edges, centerNodeId, layoutMode, theme, onNodeClick, onNodeDoubleClick, onEdgeClick }`; uses full canonical **`node_ref`** (`bwd-kb-shared:CASE-0001`, `bwd-kb-alpha:CASE-0001`, `pat:PAT-001`, `vocab:tech:maven:3.8+`) as every G6 node `id`; creates & destroys the `Graph` cleanly in `useEffect` cleanup (guarding React 19 StrictMode double-mount & theme toggles); renders 7-node-type muted palette, dashed **Combo** containers (`bwd-kb-shared` vs `bwd-kb-<product>`), curved labeled edges (8 closed edge types), Force/Dagre switch, **click-node drawer dispatched strictly by node type** (`case|knowledge|pitfall` → Markdown drawer; `problem_pattern` → Pattern summary + Workbench deep-link; `category|tech_entity|scope` → Vocabulary metadata card), double-click expand next hop, and click-edge floating property popover (showing `edge_type`, declaration file & `blob_sha`);
   - **Human Knowledge & Case Search (`POST /api/v1/kb/search`) + Dual-View Detail**: unlimited human search bar + filters (`status` incl. `draft`/`deprecated`, `ai_access`, repo/product, `node_type`, scope, category, snapshot selector); 1-click switch between **Structured Card View** (5-section + Pitfall Warning banner + 1-hop mini G6 graph) and **Agent Raw Markdown View**; candidate-branch edit (passing `expected_blob_sha`), history revision Diff via `GET /api/v1/kb/items/{repo_id}/{node_id}/diff` + shared `GitDiffPanel` (from Ticket `13`), cross-product sanitized promotion button, and emergency disable prep.
2. **Sub-step B · Product-Batched Wiki Migration & 3-Column Conflict Review Studio**:
   - Trigger product batch migration, display sampling quality progress bar & rejection threshold status (`GET /api/v1/kb/wiki-migrations/batches/{batch_id}`);
   - Batch approve high-confidence CI-passing rows; open **3-Column Review** (`Frozen Imported Wiki Source` | `Existing Human-Edited BWD File` | `Proposed Merged Diff` via `GitDiffPanel`) for `conflict` / low-confidence rows.

## Explicitly Out of Scope
- Do NOT implement v1.1 Domain Atlas, AI Q&A switch, or Agent Search Debugger.

## Acceptance Criteria & Verification Scenarios
- [ ] AntV G6 v5 renders seeded 1–2 hop graph cleanly in both Light and Dark mode; Playwright spec (`web/e2e/14-web-kb-graph-wiki.spec.ts`) waits for layout stabilization & `document.fonts.ready`, **explicitly asserts BOTH same-ID nodes (`bwd-kb-shared:CASE-0001` & `bwd-kb-alpha:CASE-0001`) exist distinctly**, clicks a `case` node (renders Markdown drawer), clicks a `problem_pattern` / `tech_entity` anchor node (renders non-Markdown summary/vocab drawer without error), clicks a specific edge verifying its declaration file (`cross_links.yaml`) renders in the popover, and toggles Light ↔ Dark themes asserting **only 1 main `<canvas>`** exists afterward.
- [ ] Human search (`POST /api/v1/kb/search`) succeeds >3 consecutive queries and filters `draft`/`deprecated` items cleanly; switching Structured ↔ Raw Markdown, viewing historical Diff via `GitDiffPanel`, and opening a Wiki `conflict` item in 3-column review all work end-to-end against seeded backend data.
- [ ] `make arch-check` confirms ONLY `components/graph/KnowledgeGraph.tsx` imports `@antv/g6`.
- [ ] `make web-verify` passes with **0 console errors, 0 page errors, 0 HTTP 5xx**.

## Mandatory Codex Deliverables
1. `make web-verify` + `make arch-check` full pass logs.
2. **6 Playwright screenshots saved in `artifacts/acceptance/14-web-kb-graph-wiki/`**:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, KB Search + AntV G6 v5 Graph with Combo boxes)
   - `03-interactive-graph-edge-and-drawer.png` (Edge property popover showing `cross_links.yaml` + right Markdown drawer open)
   - `04-interactive-wiki-3col-conflict.png` (Wiki migration 3-column conflict review)
   - `05-empty-state.png` (real empty search query result on Menu ②, zero HTTP 500)
   - `06-embed-mode.png` (`/kb?embed=1`)
3. Update `tasks/STATUS.md` marking `14` as `done` with screenshot paths.

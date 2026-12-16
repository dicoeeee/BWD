# 14: Web Menu ② Knowledge Search, AntV G6 v5 Subgraph Explorer & Wiki Migration (M5)

- **Milestone**: M5 · Unified BWD Web SPA
- **Blocked by**: `07: KB 5-Filter Retrieval, Local Embed/Rerank, Agent HTTP Tools & ANTI-03`, `13: Web Design System Shell, Multi-Skill Context, ?embed=1, Menu ① Overview & Menu ⑤ Task Audit`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `web/DESIGN_SYSTEM.md` (§4.1, §4.2, §5), `contracts/api.md` (§3), `01_phase1_design/BWD_知识库与案例库存储展示设计方案.md` (§6)

## What to Build
Implement Menu ② `知识与案例库` (`web/src/features/kb/`) and the reusable AntV G6 v5 graph wrapper (`web/src/components/graph/KnowledgeGraph.tsx`). **KB remains global & unsplit across Skills: switching the top-bar `SkillSelector` MUST NOT alter KB authorization, snapshot selection, or repo visibility** (zero schema change). *(Recommended sequential sub-steps: Sub-step A = AntV G6 v5 Graph Wrapper, KB Search & Dual-View Detail with Historical Diff; Sub-step B = Product-Batched Wiki Migration & 3-Column Conflict Studio)*:

1. **Sub-step A · Encapsulated AntV G6 v5 Knowledge Graph + Human Search & Dual-View Detail**:
   - **`components/graph/KnowledgeGraph.tsx`** (sole file importing `@antv/g6`): consumes plain `{ nodes, edges, centerNodeId, layoutMode, theme, onNodeClick, onNodeDoubleClick, onEdgeClick }`; supports deep-link URL params **`/kb?node_ref=pat:PAT-...&snapshot_id=...`** (preserving original `PAT-*` anchor & optional snapshot, showing a friendly notice when no visible linked case exists); fetches subgraphs via a **thin human Web endpoint `POST /api/v1/kb/graph`** (reusing `KnowledgeBase.graph(...)` so the UI never calls Agent `/tools/graph`, avoiding fake `run_id`s / `kb_usage_logs` pollution / 60s budget) and discards stale out-of-order responses when switching snapshots; uses full canonical **`node_ref`** as every G6 node `id`; exposes stable `edge_id` plus declaring repo, file path & `blob_sha` on `GraphEdge` (supporting parallel edges); creates & destroys `Graph` cleanly in `useEffect` cleanup (guarding React 19 StrictMode double-mount & theme toggles); renders 7-node-type muted palette, dashed **Combo** containers (`bwd-kb-shared` vs `bwd-kb-<product>`), curved labeled edges (8 closed edge types), Force/Dagre switch, **click-node drawer dispatched strictly by node type** (`case|knowledge|pitfall` → Markdown drawer; `problem_pattern` → Pattern summary keeping original `PAT-*` anchor enriched at Layer 4 with current `status`, `occurrences_4w`, & `skill_id` + Workbench deep-link; `category|tech_entity|scope` → Vocabulary metadata card from `KbVocabSnapshot`), double-click expand next hop, and click-edge floating property popover;
   - **Human Knowledge & Case Search (`POST /api/v1/kb/search`) + Dual-View Detail**: unlimited human search bar + pre-recall server filters (`status` incl. `draft`/`deprecated`, `ai_access`, **`repo_id`**, `node_type`, **4-layer `scope` (`scope.level`)**, category, snapshot selector; keep `hit_30d` non-blocking/deferred to v1.1 if unpopulated); 1-click switch between **Structured Card View** (5-section + Pitfall Warning banner + 1-hop mini G6 graph) and **clearly labeled read-only Agent Raw Markdown Preview**; **candidate-branch editor binds strictly to original Git Markdown (`Item.markdown`)** — NEVER saving Agent preview text back! Explicitly separate **historical Diff commit SHAs** (`GET /api/v1/kb/items/{repo_id}/{node_id}/diff` + shared `GitDiffPanel`) from **candidate edit `expected_blob_sha`** (`409` preserves unsaved draft + prompts refresh/retry); include cross-product sanitized promotion PR modal and emergency disable prep whose pending-release CTA deep-links directly to **`/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=<id>`**.
2. **Sub-step B · Product-Batched Wiki Migration & 3-Column Conflict Review Studio**:
   - Trigger product batch migration, display sampling quality progress bar & rejection threshold status (`GET /api/v1/kb/wiki-migrations/batches/{batch_id}`), clearly distinguishing **3 states** (`sampling passed` / `row approved` / `written to Git`);
   - Once sampling passes (`batch.status == 'approved'`), select eligible rows (`pending` with non-empty `wiki_revision`) and sequentially invoke `POST /api/v1/kb/wiki-migrations/{migration_id}/decision` (reporting succeeded / `409` / failed summary with retry; display `confidence` pass-through only);
   - Open **read-only 3-Column Review** (`Frozen Imported Wiki Source` | `Existing Human-Edited BWD File` fetched on demand per `migration_id` via scoped `GET /api/v1/kb/wiki-migrations/{migration_id}` reading `candidate/wiki` body + `(commit, blob_sha)` | `Proposed Merged Diff` via `GitDiffPanel`) for `conflict` / low-confidence rows, paired with `reject` action + manual resolution guidance.

## Explicitly Out of Scope
- Do NOT implement v1.1 Domain Atlas, AI Q&A switch, or Agent Search Debugger.
- **Confirmed Phase 1 light-scope trims (v1.1)**: NO online merge editor inside the Wiki conflict studio committing merged Markdown & re-running CI; NO bulk pre-CI pipeline or synthetic `confidence` scoring; NO `source` filter or new `hit_30d` aggregation pipeline on `/kb/search`; NO arbitrary remote `candidate/kb` fetch endpoint for online 3-way `409` diffing; NO schema changes.

## Acceptance Criteria & Verification Scenarios
- [x] AntV G6 v5 renders seeded 1–2 hop graph cleanly via `POST /api/v1/kb/graph` (zero Agent `/tools/graph` or `kb_usage_logs` pollution) in Light & Dark mode; Playwright spec (`web/e2e/14-web-kb-graph-wiki.spec.ts`) waits for layout stabilization & `document.fonts.ready`, **explicitly asserts BOTH same-ID nodes (`bwd-kb-shared:CASE-0001` & `bwd-kb-alpha:CASE-0001`) exist distinctly**, verifies parallel edges, verifies switching the top-bar `SkillSelector` does NOT alter KB authorization or snapshot visibility, clicks a `case` node (invisible pitfall never leaks Agent preview into Git editor save), clicks a renamed `tech_entity` & soft-merged `problem_pattern` anchor, clicks an edge checking `cross_links.yaml` + `blob_sha`, and toggles Light ↔ Dark asserting **only 1 main `<canvas>`**.
- [x] Human search (`POST /api/v1/kb/search`) succeeds >3 consecutive queries and filters `draft`/`deprecated`, `repo_id`, and `scope.level` cleanly; candidate edit `409` preserves draft; historical Diff via `GitDiffPanel`, sanitized promotion PR, emergency disable deep-link (`/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=<id>`), and Alpha Wiki `conflict` 3-column read-only review + `reject` all pass end-to-end.
- [x] `make arch-check` confirms only `components/graph/KnowledgeGraph.tsx` imports `@antv/g6`. Verify `make openapi` twice, backend acceptance per AGENTS.md §5.1, `make web-verify` and zero database schema diff. All positive flows and all six official screenshots require **0 console errors, 0 page errors, 0 HTTP 5xx, 0 horizontal overflow**. Only the four [explicit negative cases](../web/DESIGN_SYSTEM.md#5-mandatory-playwright-visual--functional-verification) may each record exactly one matching native resource error (unlinked PAT graph POST 404, explicit and default snapshot item PUT 409, Wiki decision POST 409). Keep raw counts and exact method, URL, status and console event assertions. Any other console error, page error, HTTP 5xx or overflow fails acceptance.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/14-web-kb-graph-wiki/`** (`rework-N/`): `README.md`, `files.txt`, `red.log`, `arch-check.log`, `openapi.log`, `targeted.log`, `affected.log`, `test.log`, `parallel-summary.log`, `schema-zero-diff.log`, `web-verify.log` (raw per-case counts with explicit expected resource errors identified separately).
2. **6 real-backend Playwright screenshots saved in `artifacts/acceptance/14-web-kb-graph-wiki/`** *(follow `web/DESIGN_SYSTEM.md §5`)*:
   - `01-main-light.png` & `02-main-dark.png` (`1440×900`, KB Search + AntV G6 v5 Graph with Combo boxes)
   - `03-interactive-graph-edge-and-drawer.png` (Edge property popover showing `cross_links.yaml` + right Markdown drawer open)
   - `04-interactive-wiki-3col-conflict.png` (Wiki migration 3-column conflict review)
   - `05-empty-state.png` (real empty search query result on Menu ②, zero HTTP 500)
   - `06-embed-mode.png` (`/kb?embed=1`)
3. Submit `14` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

## 2026-12-15 · 工单 14 初次本地验收交接（历史记录）

基线 `main@b01f6ef`。前置工单 07、13 均为 `done`。本票交付全局 KB 检索、G6 图谱和节点详情、Git 候选编辑与治理，以及 Wiki 分批迁移和三栏只读审校。仅更新 API 契约与生成类型，数据库结构未改。当前待三方验收，未提交，未开启后续工单。

| 本地检查 | 结果 |
|---|---|
| `make arch-check` | 导入契约 7/7，架构测试 7/7，Ruff、严格 mypy 219 文件及前端 ESLint 通过。G6 仅一处导入 |
| `make openapi` | 通过，重复生成一致。DDL、ORM 和迁移零差异 |
| `make test PYTEST_ARGS='tests/kb/test_web.py tests/kb/test_http.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/ticket11c/test_graph.py tests/integration/test_anti_03.py tests/workbench/test_anti_03_replay.py -rs'` | 21 passed |
| `make test` | 1,350 passed，1 skipped（实机 iCode 未启用），0 warnings，1,857.21 秒 |
| `make web-verify` | 34 passed，含工单 14 的 10 项。原始 console.error、pageerror、HTTP 5xx、横向溢出均为 0，77 次控件检查均通过，6 张 1440×900 实拍图已逐张复核 |

[验收包、命令与验证边界](../artifacts/acceptance/14-web-kb-graph-wiki/README.md) · [改动文件](../artifacts/acceptance/14-web-kb-graph-wiki/files.txt) · [后端全量](../artifacts/acceptance/14-web-kb-graph-wiki/test.log) · [Web 日志](../artifacts/acceptance/14-web-kb-graph-wiki/web-verify.log)

## 2026-12-15 · 第 1 轮返工交接

状态保持 `in_review`，待复验。仅处理本轮五项问题。紧急停用分支以线上仓库提交为父提交，经已发布 Wiki 冷启动后的完整树校验和真实发布验证。编辑冲突后固定原快照，刷新和切换核对快照保留草稿。公共条目的 Agent 预览可按单个产品或仅公共仓查看，卡片、图谱、检索及 Git 原文保持全局。Wiki 对已批准但未写入的条目按原审批 SHA 补写，文件冲突仍走三栏审校。浏览器测试已移除请求代发。

| 检查 | 本轮结果 |
|---|---|
| [失败回归](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/red.log) · [专项命令](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/targeted.log) | 先复现后端 3 项、浏览器 6 项失败。修复后专项 49 passed |
| `make test-affected` · `make test-parallel` | 测试映射和契约改动触发全量回退。按本轮要求单独执行最终并行全量一次。[两次均为 1,353 passed、1 skipped、0 条 pytest 告警](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/parallel-summary.log)，唯一跳过为实机 iCode 未启用。无遗漏和重复，资源清理已验证 |
| `make arch-check` · `make openapi` 两次 | 导入契约与架构测试均 7/7，Ruff、严格 mypy 219 文件、ESLint 通过，G6 仅一处导入。生成结果一致，DDL、ORM、Alembic 零差异 |
| `make web-verify` | 37 passed，含本票 13 项。32 个页面用例含 6 张正式截图均为零控制台错误，4 个负向用例各有 1 条对应原生 404 或 409 资源日志，另 1 项无页面。无非预期控制台错误、页面异常、HTTP 5xx 或横向溢出。85 次控件检查通过 |

[返工验收包与验证边界](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/README.md) · [本轮改动](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/files.txt) · [Web 原始日志](../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/web-verify.log)

## 2026-12-15 · 第 2 轮返工交接

维持 `in_review`，等待复验。限定 Alpha 可读的共享仓反例在默认预览为空时，审核员仍能从结构化卡片、仅公共仓和 Alpha 视角发起紧急停用。普通读者没有入口。条目详情按线上快照、条目状态、AI 可读标记和复合快照构建资格返回 `can_prepare_emergency_disable`。预览隔离与实际发布校验保持原样。已统一 AGENTS.md、设计系统和工单的负向错误统计要求。

- [失败回归](../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/red.log) 覆盖后端 1 项、浏览器 2 项。修复后专项 50 passed。独立复验脚本副本的两项交叉场景通过，真实临时环境的停用发布返回 200。
- `make test-affected` 在最终代码上全量回退，[1,354 passed、1 skipped、0 条 pytest 告警](../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/parallel-summary.log)。1,355 个节点无遗漏或重复，跳过项仅为未启用的实机 iCode。按 §5.1 未重复执行全量。
- `make arch-check` 通过，G6 唯一导入。`make openapi` 两次生成一致。DDL、ORM、Alembic 零差异。
- `make web-verify` 39 passed，含本票 15 项，91 次控件检查通过。34 个页面用例和 6 张正式截图原始控制台错误为 0。4 个负向用例各 1 条严格匹配的原生 404 或 409 资源日志。另 1 项不打开页面。非预期控制台错误、页面异常、HTTP 5xx 和横向溢出均为 0。

[本轮验收包与命令](../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/README.md) · [改动清单](../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/files.txt) · [交叉复验](../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/cross-check.log)

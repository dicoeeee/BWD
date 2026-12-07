# 07: KB 5-Filter Retrieval, Local Embed/Rerank, Agent HTTP Tools & ANTI-03 (M2)

- **Milestone**: M2 · Knowledge Base & GraphRAG
- **Blocked by**: `06: KB Multi-Repo Git CI Validator, Idempotent Indexer & Snapshot Graph`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§2), `contracts/enums.md` (§0, §3), `contracts/ports.md` (§5, §6, §8), `contracts/api.md` (§3), `01_phase1_design/BWD_知识库与案例库存储展示设计方案.md` (§5, §8.3)

## What to Build
Complete `domains/kb/` online retrieval, the 6 server-side Agent HTTP tool endpoints (`/api/v1/kb/tools/*`), human Web search endpoint, and multi-batch Wiki migration backend. *(Note: standalone `bwd kb` CLI binary & MCP server are intentionally **deferred out of this web/API repo** to a separate client repository using a single-binary stack such as Go/Rust, consuming `contracts/api/openapi.json` over HTTP.)* **(Recommended sequential sub-steps for clean 1–2 session delivery: Sub-step A = 5-Filter Retrieval, Local 512d Model + `bge-reranker-base`, 6 Agent HTTP Tool Endpoints, Shared BWD+Wiki Budget, Human Web Search & `ANTI-03`; Sub-step B = Multi-Batch Wiki Migration & Sampling Gate)**:
1. **Sub-step A · 5-Filter Retrieval, Local Models, Agent HTTP Tool Endpoints, Shared Budget & Human Search**:
   - **5 BWD Tool Endpoints & 5 Mandatory Read Filters (`POST /api/v1/kb/tools/{ls,grep,read,search,graph}`)**: apply all 5 filters identically across BWD `ls`, `grep`, `read` (BWD `node_ref` + inline pitfalls/conflicts incl. declaring file permission check), `search`, `graph`, main-snapshot `grep`, and any server cache key — `snapshot_id` lock, `repo_id IN ('bwd-kb-shared', 'bwd-kb-<trusted_product>')`, **trusted `access_scope`** (`internal-public | product:<id> | project:<prod>/<proj>`, narrow-only params), `ai_access=true`, `status IN ('published', 'needs_review')`; **all 5 BWD tool responses return the resolved `snapshot_id`**;
   - **In-Process Local Embedding & Cross-Encoder Rerank (`domains/kb/_internal/embedding.py`, `reranker.py`, NOT external `adapters/`)**: `BWD_KB_MODEL_MODE=stub` (deterministic **512-dim** vector + lexical rerank for CI) and `local_onnx` (locked **`BAAI/bge-small-zh-v1.5`** 512d + **`BAAI/bge-reranker-base`** loaded strictly offline from `BWD_KB_MODEL_DIR` with pinned SHA256; changing embedding model increments `indexer_version`);
   - **Wiki Fallback & Shared Per-Failure-Object Budget (BWD + Wiki)**: expose **`POST /api/v1/kb/tools/wiki_search`** (proxying `CorpWikiPort.search_fallback` scoped to the caller's authorized `product_id`, **without requiring an active BWD snapshot**, logging `case_source_id='corp-wiki', snapshot_id=NULL` in `kb_usage_logs`), AND allow **`POST /api/v1/kb/tools/read`** to read either a BWD `node_ref` or a Wiki `wiki_page_id` (proxying `CorpWikiPort.get_page` within caller's authorized product scope, logging `case_source_id='corp-wiki', snapshot_id=NULL`, no active BWD snapshot required). BWD `grep` (incl. pagination), `search`, `read` (both BWD & Wiki), and `wiki_search` share the exact same per-`(run_id, failure_object_key)` counter (≤ 3 searches, ≤ 3 full doc reads, shared 60s deadline from `budget_started_at`); `grep` returns ONLY matched line + 1 line before/after (≤ 1,500 tokens);
   - **Human Web Search Endpoint (`POST /api/v1/kb/search`)**: zero agent 3-search cap; enforces `snapshot_id` + `repo_id` + trusted `access_scope`, while allowing reviewers (`is_bwd_reviewer=True`) to filter `status` (including `draft`, `deprecated`) and `ai_access` (`true`/`false`). *(Phase 1 keeps the minimal `TrustedCallerIdentity` contract unchanged: endpoint separation relies on the controlled client calling only `/api/v1/kb/tools/*`; blocking agent credentials from `/api/v1/kb/search` at the SSO/API gateway is verified in E1.)*
   - **OpenAPI-Ready Tool Contract & Structured Errors**: export clean request/response schemas for all 6 `/api/v1/kb/tools/*` endpoints to `contracts/api/openapi.json` and return explicit structured HTTP errors (`{code, message, detail, request_id}`) for budget exhausted, deadline exceeded, forbidden scope, and not found so a future external client can implement client-side 3s per-call timeout & fail-stop deterministically (`apps/cli/` stays an empty reserved package; client 3s timeout / fail-stop is verified in E1);
   - **Offline Retrieval Benchmark Script**: runnable against 20–30 realistic seeded Chinese/English error queries measuring Top-K recall, false-association rate, and P95 latency (base vs +1–2 hop graph + Cross-Encoder).
2. **Sub-step B · Product-Batched Wiki Migration & Multi-Batch Conflict Guard**:
   - Bulk import via `CorpWikiPort` + `AgentRuntimePort` drafting into `kb_wiki_migration_batches` & `kb_wiki_migrations` (using `UNIQUE (batch_id, wiki_page_id, target_repo_id, target_node_id)` so re-imports create new batch rows while preserving prior batches' frozen source/draft/review history!);
   - Persist frozen `source_content_uri` & `source_content_sha256`; nullable `wiki_revision` forces `review_status='pending'`;
   - Detect human edits by looking up the latest approved `last_applied_blob_sha` across prior batches on re-import (`conflict`) AND passing `expected_blob_sha` to `KbGitPort.commit_candidate_edit`;
   - Enforce product batch sampling (`sample_size`, `sampled_checked`, `sampled_passed`, `reject_threshold`) and reviewer-only approval (`is_bwd_reviewer=True`).

## Explicitly Out of Scope
- **Do NOT implement the standalone `bwd kb` CLI or MCP server in this ticket/repository** (deferred to a separate standalone client repository in a single-binary language such as Go/Rust, consuming `POST /api/v1/kb/tools/*` via `contracts/api/openapi.json`; leave `backend/src/bwd/apps/cli/__init__.py` untouched as an empty placeholder so existing architecture guards pass).
- Do NOT snapshot reranker model or ranking config versions (Phase 1 boundary).
- Do NOT build v1.1 Domain Atlas, human AI Q&A, or offline pack.

## Acceptance Criteria & Verification Scenarios
- [x] **`ANTI-03` Automated Integration Test Passes**: concurrent two-product commits + `cross_links.yaml` conflict edge deletion preserving endpoints + private-project `cross_links.yaml` linking 2 public cases hidden across `graph`/`search`/`read` + same `node_id` across shared & product repo + historical snapshot replay with `PAT-*` anchors + forged `project` parameter blocked by `access_scope`.
- [x] **Shared Budget, Wiki Fallback & Human Search Tests Pass**: (1) two distinct `failure_object_key`s in the same round get independent 3-search/3-doc/60s budgets; (2) the same `(run_id, failure_object_key)` calling BWD `grep` (incl. pagination) + `search` + `/api/v1/kb/tools/wiki_search` shares a single 3-search cap, and reading 2 BWD docs + 1 Wiki page via `/api/v1/kb/tools/read` exhausts the shared 3-doc cap (4th read rejected with explicit structured error); (3) `wiki_search` and Wiki `read` succeed even when no active BWD snapshot exists (still enforcing trusted product authorization and recording `case_source_id='corp-wiki', snapshot_id=NULL`); (4) `POST /api/v1/kb/search` succeeds beyond 3 searches and lets reviewers filter `draft`/`deprecated`/`ai_access=false` while still enforcing `access_scope`.
- [x] Marking an item `deprecated` or `ai_access=false` and switching to a ready revision snapshot immediately removes it from all Agent tools AND `read` inline pitfalls/conflicts.
- [x] **Multi-batch Wiki re-import test**: importing page P in Batch 1, manually editing Git target, then re-importing page P in Batch 2 preserves Batch 1's frozen source/approved row untouched while marking Batch 2's row `conflict`; missing `wiki_revision` stays `pending`; stale `expected_blob_sha` returns conflict; sampling pass rate below `reject_threshold` marks batch `rejected_below_threshold`.
- [x] Offline model-loading test verifies zero-network loading & 512-dim parity; benchmark runs cleanly on 20–30 seeded queries; `make arch-check`, `make test`, `make openapi`, and `make web-verify` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report including `tests/integration/test_anti_03.py`, budget accounting tests, emergency deprecation smoke test, and Wiki conflict detection test.
2. HTTP smoke output against the seeded snapshot covering all 6 `/api/v1/kb/tools/{ls,grep,read,search,graph,wiki_search}` endpoints (including structured budget/error responses), `POST /api/v1/kb/search`, the 4 Wiki migration endpoints (`POST/GET /api/v1/kb/wiki-migrations/batches*`, `GET /api/v1/kb/wiki-migrations`, `POST /api/v1/kb/wiki-migrations/{migration_id}/decision` incl. non-reviewer `403` and stale SHA `409`), plus offline retrieval benchmark output.
3. Submit `07` as `in_review` in this ticket and `tasks/STATUS.md` for three-way acceptance.


## 2026-12-07 本地自验与三方验收交接

基线 `de89184`。六个 Agent 工具、人工检索、四个 Wiki 迁移操作及其 OpenAPI / TypeScript 类型已交付。检索共用快照权限、图边三点校验和按失败对象记账的事务。迁移通过 Celery 生成冻结草稿，抽检通过后以目标 blob SHA 为条件写入候选分支。[改动文件清单](../artifacts/acceptance/07/files.txt)

| 实跑命令 | 结果 |
|---|---|
| `make arch-check` | 7 项导入契约、7 项架构测试，Ruff、mypy（124 个文件）和 ESLint 通过。 |
| `make test` | **433 passed, 1 skipped**，耗时 351.72 秒。跳过项为需显式开启的 iCode 实机烟测。 |
| `make test PYTEST_ARGS='-vv tests/integration/test_anti_03.py tests/kb/test_tool_budget.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/kb/test_offline_models.py'` | 13 passed。覆盖了 ANTI-03、两源预算、停用切换、缺失修订、抽检、人工编辑竞态及本地 ONNX 推理。 |
| `make test PYTEST_ARGS='tests/kb/test_seeded_tool_smoke.py -s --tb=short'` | 1 passed。隔离种子环境实跑 11 个接口、19 次 HTTP 请求。 |
| `make kb-benchmark` | 24 题；四路基线与重排加一、二跳的 Recall@3 均为 24/24，首条误配分别为 5/24、1/24、1/24。 |
| `make openapi`、`make web-verify` | 生成契约和前端类型成功，TypeScript 与 Vite 构建通过。 |

[验收包、指标口径及日志索引](../artifacts/acceptance/07/README.md) · [全量日志](../artifacts/acceptance/07/test.log) · [专项](../artifacts/acceptance/07/targeted.log) · [HTTP](../artifacts/acceptance/07/http-smoke.log) · [基准](../artifacts/acceptance/07/benchmark.log)

本次模型质量与延迟数据来自仓内夹具的 stub 基准。ONNX 加载及真实推理由两份微型模型夹具独立验证。工单等待三方验收。

## 2026-12-07 评审返工复核

两项 P1 已修复。Wiki 迁移按固定基线中的目标文件历史核实写入提交，并校验审核标识或既有批准回执。超时工具调用在记账事务内抛出 408，首次超时后由下一次成功调用建立预算。P2 已补全 `reject` 请求的必填字段与可空 SHA 格式。

`make arch-check` 通过（7 项契约、7 项架构测试、mypy 125 个文件，Ruff、ESLint 通过）。`make test` **439 passed, 1 skipped**。Wiki、预算与 Git 端口专项 **17 passed**。`make openapi` 和 `make web-verify` 通过，工单保持 `in_review`。[本轮命令与验收日志](../artifacts/acceptance/07/README.md#2026-12-07-评审返工)

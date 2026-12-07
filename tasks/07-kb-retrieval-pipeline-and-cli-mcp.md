# 07: KB 5-Filter Retrieval, Local Embed/Rerank, Agent HTTP Tools & ANTI-03 (M2)

- **Milestone**: M2 · Knowledge Base & GraphRAG
- **Blocked by**: `06: KB Multi-Repo Git CI Validator, Idempotent Indexer & Snapshot Graph`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§2), `contracts/enums.md` (§0, §3), `contracts/ports.md` (§5, §6, §8), `contracts/api.md` (§3), `01_phase1_design/BWD_知识库与案例库存储展示设计方案.md` (§5, §8.3)

## What to Build
Complete `domains/kb/` online retrieval, the 6 server-side Agent HTTP tool endpoints (`/api/v1/kb/tools/*`), human Web search endpoint, and multi-batch Wiki migration backend. *(Note: standalone `bwd kb` CLI binary & MCP server are intentionally **deferred out of this web/API repo** to a separate client repository using a single-binary stack such as Go/Rust, consuming `contracts/api/openapi.json` over HTTP.)* **(Recommended sequential sub-steps for clean 1–2 session delivery: Sub-step A = 5-Filter Retrieval, Local 512d Model + `bge-reranker-base`, 6 Agent HTTP Tool Endpoints, Shared BWD+Wiki Budget, Human Web Search & `ANTI-03`; Sub-step B = Multi-Batch Wiki Migration & Sampling Gate)**:
1. **Sub-step A · 5-Filter Retrieval, Local Models, Agent HTTP Tool Endpoints, Shared Budget & Human Search**:
   - **5 Mandatory Read Filters & 6 Server-Side HTTP Tool Endpoints (`POST /api/v1/kb/tools/{ls,grep,read,search,graph,wiki_search}`)**: apply all 5 filters identically across every Agent HTTP tool endpoint, `read` inline pitfalls/conflicts (incl. declaring file permission check), graph traversal, main-snapshot `grep`, and any server cache key — `snapshot_id` lock, `repo_id IN ('bwd-kb-shared', 'bwd-kb-<trusted_product>')`, **trusted `access_scope`** (`internal-public | product:<id> | project:<prod>/<proj>`, narrow-only params), `ai_access=true`, `status IN ('published', 'needs_review')`; **all 5 BWD tool endpoints return the resolved `snapshot_id`**;
   - **In-Process Local Embedding & Cross-Encoder Rerank (`domains/kb/_internal/embedding.py`, `reranker.py`, NOT external `adapters/`)**: `BWD_KB_MODEL_MODE=stub` (deterministic **512-dim** vector + lexical rerank for CI) and `local_onnx` (locked **`BAAI/bge-small-zh-v1.5`** 512d + **`BAAI/bge-reranker-base`** loaded strictly offline from `BWD_KB_MODEL_DIR` with pinned SHA256; changing embedding model increments `indexer_version`);
   - **Shared Per-Failure-Object Retrieval Budget (BWD + Wiki)**: expose **`POST /api/v1/kb/tools/wiki_search`** (proxying `CorpWikiPort.search_fallback`, writing `case_source_id='corp-wiki', snapshot_id=NULL` in `kb_usage_logs`) sharing the exact same per-`(run_id, failure_object_key)` counter with BWD `grep` (incl. pagination), `search`, and `read` (≤ 3 searches, ≤ 3 full doc reads, shared 60s deadline from `budget_started_at`); `grep` returns ONLY matched line + 1 line before/after (≤ 1,500 tokens);
   - **Human Web Search Endpoint (`POST /api/v1/kb/search`)**: zero agent 3-search cap; enforces `snapshot_id` + `repo_id` + trusted `access_scope`, while allowing reviewers (`is_bwd_reviewer=True`) to filter `status` (including `draft`, `deprecated`) and `ai_access` (`true`/`false`);
   - **OpenAPI-Ready Tool Contract**: keep request/response schemas for all 6 `/api/v1/kb/tools/*` endpoints clean and exported to `contracts/api/openapi.json` so a future external CLI/MCP client can consume them directly without changing server code (`apps/cli/` stays an empty reserved package);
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
- [ ] **`ANTI-03` Automated Integration Test Passes**: concurrent two-product commits + `cross_links.yaml` conflict edge deletion preserving endpoints + private-project `cross_links.yaml` linking 2 public cases hidden across `graph`/`search`/`read` + same `node_id` across shared & product repo + historical snapshot replay with `PAT-*` anchors + forged `project` parameter blocked by `access_scope`.
- [ ] **Shared Budget & Human Search Tests Pass**: (1) two distinct `failure_object_key`s in the same round get independent 3-search/3-doc/60s budgets; (2) the same `(run_id, failure_object_key)` calling BWD `grep` (incl. pagination) + `search` + `/api/v1/kb/tools/wiki_search` shares a single 3-search / 3-doc / 60s cap; (3) `POST /api/v1/kb/search` succeeds beyond 3 searches and lets reviewers filter `draft`/`deprecated`/`ai_access=false` while still enforcing `access_scope`.
- [ ] Marking an item `deprecated` or `ai_access=false` and switching to a ready revision snapshot immediately removes it from all Agent tools AND `read` inline pitfalls/conflicts.
- [ ] **Multi-batch Wiki re-import test**: importing page P in Batch 1, manually editing Git target, then re-importing page P in Batch 2 preserves Batch 1's frozen source/approved row untouched while marking Batch 2's row `conflict`; missing `wiki_revision` stays `pending`; stale `expected_blob_sha` returns conflict; sampling pass rate below `reject_threshold` marks batch `rejected_below_threshold`.
- [ ] Offline model-loading test verifies zero-network loading & 512-dim parity; benchmark runs cleanly on 20–30 seeded queries; `make arch-check`, `make test`, `make openapi`, and `make web-verify` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report including `tests/integration/test_anti_03.py`, budget accounting tests, emergency deprecation smoke test, and Wiki conflict detection test.
2. HTTP smoke output for all 6 `/api/v1/kb/tools/{ls,grep,read,search,graph,wiki_search}` endpoints (and `POST /api/v1/kb/search`) plus offline retrieval benchmark output against the seeded snapshot.
3. Submit `07` as `in_review` in this ticket and `tasks/STATUS.md` for three-way acceptance.

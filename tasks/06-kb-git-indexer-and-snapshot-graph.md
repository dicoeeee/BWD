# 06: KB Multi-Repo Git CI Validator, Idempotent Indexer & Snapshot Graph (M2)

- **Milestone**: M2 · Knowledge Base & GraphRAG
- **Blocked by**: `03: External Ports, Fault-Injectable Mocks, icode Bridge & Contract Tests`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§2), `contracts/enums.md` (§0, §3), `contracts/ports.md` (§8), `contracts/api.md` (§3), `01_phase1_design/BWD_知识库与案例库存储展示设计方案.md` (§2, §3, §4, §8.1)

## What to Build
Implement the Git truth-source ingestion, static CI admission validator, and snapshot-faithful PG indexing inside `domains/kb/` (`facade.py` + `_internal/`):
1. **Commit-Time Static Git CI Validator (`domains/kb/_internal/ci_validator.py`)**: validate controlled vocabularies (`category`, `tech_entities`, `scope`) against the target `shared_commit_sha`'s `_meta/*.yaml`, enforce strictly one-way references (`product → shared` only), enforce **closed 8 `KbEdgeType` values + valid source/target type matrix** from `contracts/enums.md §3` (`derived_from` stays metadata-only, NEVER emits a graph edge!), validate mandatory explicit `access_scope` matching `contracts/enums.md §0` (reject missing `access_scope`!), reject reserved prefixes (`pat`, `vocab`, `shared`) as `repo_id`, and reject plaintext secrets/credentials/tokens.
2. **Idempotent Multi-Repo Git Indexer (`domains/kb/_internal/indexer.py`)**:
   - Compute deterministic **`repo_commits_digest`** from sorted `(repo_id, commit_sha, indexer_version)` pairs so concurrent identical builds converge cleanly; if an existing row with the same `repo_commits_digest` has `build_status='failed'`, reset it to `'building'` and rebuild cleanly;
   - Build content blobs keyed strictly by `(blob_sha, indexer_version)` in `kb_blobs` (NO `repo_id/file_path/node_id`, using `vector(512)`) and raw edges in `kb_blob_edges`;
   - Populate `kb_vocab_snapshots` pinned to `shared_commit_sha`;
   - Build composite snapshots (`kb_snapshots` + `kb_snapshot_blobs`), **explicitly including `relations/cross_links.yaml` (`node_id='META:cross_links'`, `node_type='meta_cross_links'`, carrying its repo's `access_scope` / `status` / `ai_access`)**, and flipping `build_status='ready'` only after integrity checks pass (online activation happens strictly via `domains/release` in Ticket 12!).
3. **Snapshot-Exact Graph Query Engine (`domains/kb/_internal/graph_query.py`)**:
   - **Relative reference resolution**: parse `node_ref` via `kernel.digests.parse_node_ref` (first `:` only); unqualified `src_ref`/`dst_ref` resolve against the declaring `kb_snapshot_blobs.repo_id` (while `shared:*` resolves to `bwd-kb-shared`);
   - **3-Point Edge Verification (Including Declaring File Permission Check!) + Pattern Anchor Rule**: every returned edge verifies:
     1. Declaring `kb_snapshot_blobs` row exists in target `snapshot_id` **AND ITSELF passes `repo_id`, trusted `access_scope`, `ai_access`, and `status` filters** (blocking private `cross_links.yaml` from leaking edges between two `internal-public` cases!);
     2. Source `(src_repo_id, src_node_id)` exists in snapshot & passes read filters;
     3. Destination is verified by node category (`case|knowledge|pitfall` exists in snapshot & passes filters; `category|tech_entity|scope` exists in `kb_vocab_snapshots` for `shared_commit_sha`; **`problem_pattern` (`pat:PAT-*`, `INSTANCE_OF`)** preserved strictly as an anchor target by snapshot original `pattern_id`, traversing incoming `INSTANCE_OF` edges for sibling cases without importing `domains/workbench`).
4. Expose `GET /api/v1/kb/snapshots`, `POST /api/v1/kb/snapshots/build`, `GET /api/v1/kb/items/{repo_id}/{node_id}`, `PUT /api/v1/kb/items/{repo_id}/{node_id}` (optimistic lock `expected_blob_sha`), `POST /api/v1/kb/items/{repo_id}/{node_id}/promote`, and `GET /api/v1/kb/items/{repo_id}/{node_id}/diff?from_sha=...&to_sha=...` (scoped by `AuthIdentityPort`).

## Explicitly Out of Scope
- Do NOT flip `is_active_release` directly in `domains/kb` HTTP endpoints (online activation goes strictly through `domains/release` in Ticket 12; `seed_demo.py` may seed an initial released baseline into gitignored `.local_runtime/`).
- Do NOT implement runtime `stale_alert` cron (v1.1) or retrieval search/rerank/CLI (Ticket 07).

## Acceptance Criteria & Verification Scenarios
- [x] **All 7 Required Indexing, Security & Isolation Scenarios Pass** (automated tests):
  1. Same `blob_sha` file reused across `bwd-kb-shared` and a product repo without PK collision, AND its relative edges resolve cleanly to each declaring repo;
  2. File rename and deletion reflected cleanly across consecutive snapshots;
  3. Deleting a `CONFLICTS_WITH` edge in a newer `cross_links.yaml` while keeping both case files unchanged removes the edge immediately in the new snapshot while 100% preserving it when replaying the old snapshot;
  4. Same `node_id` (`CASE-0001`) in `bwd-kb-shared` and `bwd-kb-alpha` resolved cleanly by `(repo_id, node_id)` with distinct `node_ref`s;
  5. Concurrent builds of identical `(repo_id, commit_sha, indexer_version)` converge idempotently via `repo_commits_digest`, failed builds retry cleanly from `failed → building → ready`, concurrent commits from two product repos preserve both updates, and `INSTANCE_OF → pat:PAT-*` edges survive 3-point verification;
  6. **Private declaring file negative test**: a restricted-project `cross_links.yaml` linking two `internal-public` cases is completely hidden from unauthorized callers across `graph`, `search`, and `read`;
  7. Static Git CI rejects missing `access_scope`, unknown vocab IDs, reverse `shared → product` links, `DERIVED_FROM` / open edge types, invalid source/target edge matrix pairs, and plaintext secrets; `PUT` with stale `expected_blob_sha` returns conflict.
- [x] `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` report proving all 7 indexing/snapshot/security/CI scenarios pass.
2. Seeded local bare Git repos (strictly inside gitignored `.local_runtime/kb_repos/`, generated from plain `fixtures/kb_repos/` with **40–50 realistic Chinese engineering Cases, Playbooks & Pitfalls** across `bwd-kb-shared`, `bwd-kb-alpha`, and `bwd-kb-beta`, rich `CONFLICTS_WITH`/`SUPERSEDES`/`HAS_PITFALL`/`INSTANCE_OF → pat:PAT-*` edges, and same-ID nodes across repos) + ready composite snapshot via `make seed`.
3. Submit `06` as `in_review` in this ticket and `tasks/STATUS.md` for three-way acceptance.

## 2026-12-06 本地交接

基线 `3dd207d`。KB 域已交付固定 Git 提交的静态准入、复合快照索引、声明文件与两端节点的权限核验、原始 PAT 锚点的一至二跳图查询。六个 HTTP 操作、Git 端口、种子脚本及生成的 OpenAPI 和前端类型已接入。[改动清单](../artifacts/acceptance/06/files.txt)

| 实跑命令 | 结果 |
|---|---|
| `make arch-check` | 7/7 架构契约，7/7 架构测试，112 个文件 mypy 通过，Ruff 与 ESLint 通过 |
| `make test` | 401 passed，1 skipped（可选 iCode 实机烟测） |
| `make test PYTEST_ARGS='-vv tests/kb tests/contracts/test_kb_git.py'` | 46 passed，覆盖七项验收场景与 Git 端口契约 |
| `make openapi`、`make web-verify` | OpenAPI 导出、前端类型生成、类型检查、生产构建通过 |
| `make seed`（两次）、`make kb-ci` | 同一就绪快照，46 篇中文文档、3 份关系文件、30 个受控词表节点 |

本地演示快照为 `kb-4bdf0ed58266127bafea73083e0737bd605340a68a534b9469fa84b5bcfd3ed8`。使用 `make api-dev` 已回读默认条目、原始 PAT 锚点及跨产品、跨项目访问结果。验收状态为 `in_review`，等待三方签收。[七项验收与命令日志](../artifacts/acceptance/06/README.md) · [HTTP 回读](../artifacts/acceptance/06/seed-http.log)

## 两项 P1 评审返工

静态 CI 按解析后的实际起点仓与终点仓拒绝公共仓指向产品仓的边，覆盖产品仓关系文件中的相对引用和完整仓名。增量索引用现有 `sync_cursors` 表的 `kb.compose` 记录最近确认的 ready 快照。新建或复用成功都会确认提交组合，失败请求保留上次确认位置。并发固定 Alpha、Beta 的测试核对了两个请求复用的快照 ID、后续 Beta 更新继承的 Alpha 提交，以及操作前后完整的历史快照与成员记录。

新增回归 **7 passed**。`make arch-check` 7/7 契约与 7/7 架构测试通过，112 个文件通过 mypy，Ruff 与 ESLint 通过。`make test` **408 passed，1 skipped**（可选 iCode 实机烟测）。`make kb-ci` 校验 49 个成员和 30 个受控词表节点。`make web-verify` 类型检查与生产构建通过。工单继续处于 `in_review`。[修复前后对照与四项命令日志](../artifacts/acceptance/06/README.md#两项-p1-返工)

## 本轮复审返工

1. 普通 `make seed` 只在缺少构建基线时初始化游标。通过接口确认 Alpha 修订后重跑 seed，再单独构建 Beta，所得快照仍包含该 Alpha 修订。首次 seed、补建缺失夹具、显式 `--reset`、已有发布快照及并发构建均有回归覆盖。
2. 复用 ready 快照前校验实际请求的完整 Git 提交组合。对含反向边的历史组合，单仓固定和全量固定均返回 HTTP 422，原确认位置、快照记录和成员保持完整，按 ID 可回放原图。合法组合仍返回原 ID。
3. 静态凭据扫描覆盖 Markdown 正文中的裸 GitLab Token。五种合成令牌分别经 `make kb-ci` 拒绝，诊断只报告文件和原因。前缀、脱敏示例和环境变量占位符通过固定提交对照测试。

上述快照与 seed 回归 **5 passed**，GitLab 凭据 CI 回归 **6 passed**。`make test` **419 passed，1 skipped**（可选 iCode 实机烟测）。`make arch-check`、`make kb-ci`、`make web-verify`、`make openapi` 和普通 `make seed` 均通过。本机 seed 得到本票首次交接的演示快照。当前状态为 `in_review`，等待三方验收。[复审验收记录](../artifacts/acceptance/06/README.md#本轮复审返工) · [改动清单](../artifacts/acceptance/06/files.txt)

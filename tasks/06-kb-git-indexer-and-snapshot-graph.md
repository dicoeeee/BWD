# 06: KB Multi-Repo Git CI Validator, Idempotent Indexer & Snapshot Graph (M2)

- **Milestone**: M2 · Knowledge Base & GraphRAG
- **Blocked by**: `03: External Ports, Fault-Injectable Mocks, icode Bridge & Contract Tests`
- **Status**: `ready-for-agent`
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
- [ ] **All 7 Required Indexing, Security & Isolation Scenarios Pass** (automated tests):
  1. Same `blob_sha` file reused across `bwd-kb-shared` and a product repo without PK collision, AND its relative edges resolve cleanly to each declaring repo;
  2. File rename and deletion reflected cleanly across consecutive snapshots;
  3. Deleting a `CONFLICTS_WITH` edge in a newer `cross_links.yaml` while keeping both case files unchanged removes the edge immediately in the new snapshot while 100% preserving it when replaying the old snapshot;
  4. Same `node_id` (`CASE-0001`) in `bwd-kb-shared` and `bwd-kb-alpha` resolved cleanly by `(repo_id, node_id)` with distinct `node_ref`s;
  5. Concurrent builds of identical `(repo_id, commit_sha, indexer_version)` converge idempotently via `repo_commits_digest`, failed builds retry cleanly from `failed → building → ready`, concurrent commits from two product repos preserve both updates, and `INSTANCE_OF → pat:PAT-*` edges survive 3-point verification;
  6. **Private declaring file negative test**: a restricted-project `cross_links.yaml` linking two `internal-public` cases is completely hidden from unauthorized callers across `graph`, `search`, and `read`;
  7. Static Git CI rejects missing `access_scope`, unknown vocab IDs, reverse `shared → product` links, `DERIVED_FROM` / open edge types, invalid source/target edge matrix pairs, and plaintext secrets; `PUT` with stale `expected_blob_sha` returns conflict.
- [ ] `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` report proving all 7 indexing/snapshot/security/CI scenarios pass.
2. Seeded local bare Git repos (strictly inside gitignored `.local_runtime/kb_repos/`, generated from plain `fixtures/kb_repos/` with **40–50 realistic Chinese engineering Cases, Playbooks & Pitfalls** across `bwd-kb-shared`, `bwd-kb-alpha`, and `bwd-kb-beta`, rich `CONFLICTS_WITH`/`SUPERSEDES`/`HAS_PITFALL`/`INSTANCE_OF → pat:PAT-*` edges, and same-ID nodes across repos) + ready composite snapshot via `make seed`.
3. Update `tasks/STATUS.md` marking `06` as `done`.

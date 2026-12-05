# 02: Kernel Enums, Canonical DB Schema Migration & Demo Fixtures (M0)

- **Milestone**: M0 · Foundation
- **Blocked by**: `01: Repository Scaffold, Local Infra & Architecture Guardrails`
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `contracts/enums.md`, `contracts/db/schema.sql`, `docs/architecture.md`

## What to Build
Implement Layer 1 (`backend/src/bwd/kernel/`), the canonical Alembic initial migration matching `contracts/db/schema.sql` 1-to-1 (27 tables cleanly partitioned between BWD `public` and mock `legacy_eval` schemas with ZERO cross-boundary FKs), and the deterministic non-nested local fixture base:
1. `kernel/enums.py`: all canonical `StrEnum` definitions matching `contracts/enums.md` verbatim (including closed 8 `KbEdgeType`s, `KbToolAction` with `wiki_search`, `ReleaseKind` with `rollback`, `ReleasePendingOperation`, `EvalP95EstimationBasis`, `ReleaseManualDecisionAction`, `CaseSourceId`).
2. `kernel/digests.py`: single canonical implementations of **`compute_tree_digest`** (sorted `rel_path\tmode\tfile_sha256` excluding `.git/` & `.DS_Store`), **`compute_lineage_id`** (`lin_<sha256[:12]>` MR → FP → `lin_unk_<task_id>`), **`parse_node_ref`** (split on first `:` with reserved prefixes `pat`/`vocab`/`shared`), and **`validate_access_scope`** (`internal-public | product:<id> | project:<prod>/<proj>`).
3. Extend `kernel/settings.py`, `kernel/db.py`, `kernel/auth.py` (`TrustedCallerIdentity`), `kernel/errors.py`, and shared immutable DTOs (`S8bGateEvidence`, `HostVerificationReceipt`, `RepoFileRef`, `RepoCommitRange`).
4. SQLAlchemy 2 ORM models + Alembic initial migration (`0001_phase1_initial.py`) matching `contracts/db/schema.sql` 1-to-1: **all 27 tables** (23 in `public` incl. `sync_cursors` + 4 in `legacy_eval` with zero cross-schema FKs), `vector(512)` (`BAAI/bge-small-zh-v1.5`), all partial unique indexes (`idx_kb_snapshots_single_active`, `idx_eval_runs_single_effective`, `idx_releases_single_open`, `idx_proposals_unique_active_week`), `ON DELETE RESTRICT` on frozen/audit FKs, and ALL status & domain `CHECK` constraints (including `releases.status` exact casing check so lowercase `'pending_manual_confirm'` is rejected at DB level!).
5. Wire `make db-migrate` to create & migrate an **isolated scratch database (`bwd_migrate_test`)** for `upgrade head → downgrade base → upgrade head` (keeping `make db-upgrade` strictly upgrade-only for working/enterprise databases).
6. **Plain non-`.git` fixture source trees** under `fixtures/` (NEVER commit `.git` directories inside `fixtures/` to avoid nested gitlinks!) + idempotent **`scripts/seed_demo.py` (supporting `--reset`)**: `fixtures/mini_skill_repo/`, `fixtures/kb_repos/` (base for 40–50 realistic Chinese engineering Markdown items across `bwd-kb-shared` + `bwd-kb-alpha` + `bwd-kb-beta` with `cross_links.yaml`, `_meta/` vocabs, pitfalls, same-ID nodes, and private-scope test cases), and `fixtures/ba_and_mr_samples/` spanning 3 products (`alpha`, `beta`, `gamma`). Tests & `scripts/seed_demo.py` run `git init` strictly inside gitignored `.local_runtime/` or temp dirs.

## Explicitly Out of Scope
- Do NOT implement domain workflows or HTTP business routes yet.
- Do NOT commit nested `.git/` folders inside `fixtures/`.

## Acceptance Criteria & Verification Scenarios
- [x] `make db-migrate` executes full round-trip on scratch DB `bwd_migrate_test` (`upgrade head → downgrade base → upgrade head`) without touching the main dev DB; `make db-upgrade` cleanly upgrades the working DB.
- [x] Schema parity test verifies all **27 tables** (23 `public` + 4 `legacy_eval`, zero cross-schema FKs), `ON DELETE RESTRICT` FKs, partial unique indexes (`idx_releases_single_open`, `idx_eval_runs_single_effective`, `idx_proposals_unique_active_week`), `vector(512)`, and all `CHECK` constraints (rejects `bwd_snapshot_id='wiki'`, lowercase `'pending_manual_confirm'`, `unqueried` with snapshot, `extracted` without diff URI, `failed` snapshot active, non-wiki `kb_usage_logs` with NULL snapshot, and accepts `eval_fake_fix_findings` with `candidate_diff_sha256=NULL` + non-null `evidence_digest` and legacy `{eval_id}` `eval_runs`).
- [x] `kernel/digests.py` unit tests verify `compute_tree_digest` (ignoring `.DS_Store`), `compute_lineage_id` priority order, `parse_node_ref` multi-colon `vocab:tech:maven:3.8+`, and `validate_access_scope`.
- [x] Initializing `fixtures/mini_skill_repo` into a temp Git repo verifies all 4 simulated `eval.py` modes in `< 1s`; `make arch-check` and `make test` pass 100%.

## Mandatory Codex Deliverables
1. `make db-migrate` scratch round-trip output + `make db-upgrade` output.
2. `pytest` output confirming 27-table schema parity, all DB constraint / `ON DELETE RESTRICT` / partial-unique-index negative tests, `kernel/digests.py` tests, and `mini_skill_repo` 4-mode fixture test.
3. Set this ticket and `tasks/STATUS.md` to `in_review`. Stop for three-way acceptance.

## 2026-12-04 本地自验与三方验收交接

前置工单 01 已签收。以 `73f809b` 为基线，使用 `git diff 73f809b` 审阅，包括已登记的新文件。[完整文件清单](../artifacts/acceptance/02/files.txt)列出了新增与修改的路径。未提交代码，未开始 03。

### 改动范围

- [共享内核](../backend/src/bwd/kernel/)提供 56 个枚举、239 个序列化值，统一文件摘要、血缘 ID、节点引用和访问范围，并提供可信身份、错误、数据库会话和四种不可变 DTO。回执摘要使用排除摘要字段后的 UTF-8 JSON，键排序，保留数组顺序。
- [ORM](../backend/src/bwd/kernel/models/)按表组拆分。[迁移 0001](../backend/alembic/versions/0001_phase1_initial.py)保存独立的首版 SQL，避免后续模型或契约变更影响历史迁移。降级保留扩展，不使用 `CASCADE`。[往返脚本](../scripts/migrate_scratch.py)只连接维护库 `postgres` 与 `bwd_migrate_test`。
- [样例](../fixtures/)含 46 篇中文知识库条目、受控词表与跨条目关系、三产品 BA 与 MR 素材、mini Skill。86 个源文件均为 `100644`，无嵌套 `.git` 和 gitlink。
- [种子脚本](../scripts/seed_demo.py)创建三个 KB 裸仓和一个 mini Skill 裸仓。重复播种保留现有修改，`--reset` 恢复受管 `main`、固定演示行与 `demo/` 下的样例对象。MinIO 写入由 `apps/bootstrap.py` 绑定仅供样例使用的接口。未写入既有评测服务数据，未新增业务域逻辑或 HTTP 路由。

### 默认终端实跑

七条命令均直接从仓库根目录运行，退出码均为 0。点击命令可查看完整输出。

| 命令 | 结果 |
|---|---|
| [`make up`](../artifacts/acceptance/02/up.log) | PG、Redis、MinIO 均为 `Healthy`，桶 `bwd-artifacts` 就绪 |
| [`make db-migrate`](../artifacts/acceptance/02/db-migrate.log) | `bwd_migrate_test` 的 public / legacy_eval 表数依次为 23 / 4 → 0 / 0 → 23 / 4，均为 `OK` |
| [`make db-upgrade`](../artifacts/acceptance/02/db-upgrade.log) | 工作库升级至 `0001_phase1_initial (head)` |
| [`make seed`](../artifacts/acceptance/02/seed.log) | `Seed OK: 4 bare repos, 3 tasks, 4 rounds, 3 MRs, 3 patterns, 27 MinIO objects` |
| [`make demo-reset`](../artifacts/acceptance/02/demo-reset.log) | `Reset OK: 4 bare repos, 3 tasks, 4 rounds, 3 MRs, 3 patterns, 27 MinIO objects` |
| [`make arch-check`](../artifacts/acceptance/02/arch-check.log) | import-linter 7 kept / 0 broken，grimp 7 passed，ruff、mypy（57 个文件）、ESLint 全部通过 |
| [`make test`](../artifacts/acceptance/02/test.log) | **166 passed in 13.06s**，0 失败、0 跳过 |

### 专项复核

`make test PYTEST_ADDOPTS="-rA tests/db tests/kernel tests/fixtures tests/test_demo_seed.py"` 返回 [131 passed in 5.42s](../artifacts/acceptance/02/pytest-details.log)。这些用例包含在全量 166 项中。

- [数据库 75 项](../backend/tests/db/)在不同的临时库分别执行契约 SQL、迁移、ORM 建表。三份 PostgreSQL 目录的 27 张表、399 列、102 个约束和 63 个索引一致，包含主键和唯一约束对应的索引。跨 schema 外键为 0，向量维数为 512。46 个 CHECK、11 个 RESTRICT 外键和 5 个部分唯一索引逐项核对拒绝原因，另测旧版单次评测和无 Diff 证据入库。
- [内核 39 项](../backend/tests/kernel/)和[样例 8 项](../backend/tests/fixtures/)通过。mini Skill 在临时 Git 仓运行 catalog、check、isolation、regression，合计 **0.092 秒**。
- [种子 9 项](../backend/tests/test_demo_seed.py)验证重复运行、重置、对象内容回读、分支和无关数据保留，以及不安全目标的拒绝行为。

本机默认 Docker 套接字不可用，当前工作区通过被 Git 忽略的 `.local_runtime/docker-context` 复用 `colima-bwd-ticket-01`。系统上下文未改变，服务保留运行。验收范围为本地 PostgreSQL、MinIO、Git 和模拟 Skill，未连接企业系统或启动真实 Agent。（注：上方交付件第 3 条已按 `AGENTS.md` §6 从 `done` 对齐为 `in_review`；2026-12-05 四方独立复核 0 P0/P1 并经人工签收通过。）

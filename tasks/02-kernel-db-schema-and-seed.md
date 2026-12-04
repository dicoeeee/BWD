# 02: Kernel Enums, Canonical DB Schema Migration & Demo Fixtures (M0)

- **Milestone**: M0 · Foundation
- **Blocked by**: `01: Repository Scaffold, Local Infra & Architecture Guardrails`
- **Status**: `ready-for-agent`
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
- [ ] `make db-migrate` executes full round-trip on scratch DB `bwd_migrate_test` (`upgrade head → downgrade base → upgrade head`) without touching the main dev DB; `make db-upgrade` cleanly upgrades the working DB.
- [ ] Schema parity test verifies all **27 tables** (23 `public` + 4 `legacy_eval`, zero cross-schema FKs), `ON DELETE RESTRICT` FKs, partial unique indexes (`idx_releases_single_open`, `idx_eval_runs_single_effective`, `idx_proposals_unique_active_week`), `vector(512)`, and all `CHECK` constraints (rejects `bwd_snapshot_id='wiki'`, lowercase `'pending_manual_confirm'`, `unqueried` with snapshot, `extracted` without diff URI, `failed` snapshot active, non-wiki `kb_usage_logs` with NULL snapshot, and accepts `eval_fake_fix_findings` with `candidate_diff_sha256=NULL` + non-null `evidence_digest` and legacy `{eval_id}` `eval_runs`).
- [ ] `kernel/digests.py` unit tests verify `compute_tree_digest` (ignoring `.DS_Store`), `compute_lineage_id` priority order, `parse_node_ref` multi-colon `vocab:tech:maven:3.8+`, and `validate_access_scope`.
- [ ] Initializing `fixtures/mini_skill_repo` into a temp Git repo verifies all 4 simulated `eval.py` modes in `< 1s`; `make arch-check` and `make test` pass 100%.

## Mandatory Codex Deliverables
1. `make db-migrate` scratch round-trip output + `make db-upgrade` output.
2. `pytest` output confirming 27-table schema parity, all DB constraint / `ON DELETE RESTRICT` / partial-unique-index negative tests, `kernel/digests.py` tests, and `mini_skill_repo` 4-mode fixture test.
3. Update `tasks/STATUS.md` marking `02` as `done`.

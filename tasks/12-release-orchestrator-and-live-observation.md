# 12: Unified `release_id` Orchestrator, `PENDING_MANUAL_CONFIRM`, Live Stats & ANTI-04 (M4)

- **Milestone**: M4 · Skill Evolution Workbench & Release
- **Blocked by**: `09: Verifiers, Anti-Fake-Fix 3-State Engine, Paired Gate & ANTI-01`, `11: Workbench Git Diff Proposals, Profile Sync Alerts & S8a/S8b Pre-Checks`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§4), `contracts/ports.md` (§3), `contracts/api.md` (§5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§7), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§4.1, §5.2 ANTI-04)

## What to Build
Implement `domains/release/` (`facade.py` + `_internal/`) as the **sole owner of online snapshot & Platform A activation**, plus all release read/write/recovery HTTP endpoints and post-release workbench notification hook:
1. **4 Supported `release_kind` Entry Paths + Persistent Single-Open-Release Lock (`idx_releases_single_open`)**:
   - **`standard`**: requires `batch_run_id` with **`is_standard_release=True`**, `gate_status='PASS'`, zero open `rule_triggered`, `target_enterprise_bundle_sha256` / `target_snapshot_id` matching the frozen `eval_batch_manifests`, and `proposal_ids[]`;
   - **`kb_cold_start`**: allows `expected_old_snapshot_id=NULL`, requires ready `target_snapshot_id` + Wiki batch sampling & Git CI receipt;
   - **`kb_emergency_disable`**: requires ready revision `target_snapshot_id` + Git CI + 30s retrieval smoke receipt bound to `target_snapshot_id` + **strict snapshot diff guard comparing current active snapshot vs candidate snapshot and REJECTING if any file/item other than the specified target node(s)' disable change was modified**;
   - **`rollback`**: inserted by `POST /api/v1/releases/{release_id}/rollback` with `release_kind='rollback'`, `pending_operation='rollback'`, `rolled_back_to_release_id`, **automatically acquiring `idx_releases_single_open`** so rollback and new release can NEVER run concurrently and historical `completed` rows are never overwritten!
   - **Persistent DB Lock + `pending_operation`**: verify active Platform A version & active BWD snapshot equal expected old state, then insert the `releases` row (`status='pending'`, `pending_operation='activate'|'rollback'`) guarded by PostgreSQL partial unique index `idx_releases_single_open` (plus `CHECK` on `status` exact casing!).
2. **Coordinated Switch, Pure-KB Completion, Crash Resume & Manual Confirm Pause**:
   - Step 1: Inside a single DB transaction, flip old `kb_snapshots.is_active_release=FALSE` **BEFORE** setting new `is_active_release=TRUE` (avoiding non-deferrable `idx_kb_snapshots_single_active` conflict, verifying `build_status='ready'` and `expected_old_snapshot_id`), record `kb_switch_receipt` and `status='kb_switched'`;
   - **Pure-KB Completion (`is_kb_only` / `kb_cold_start` / `kb_emergency_disable`)**: immediately invoke the shared finalizer setting `activated_at=now()`, `status='completed'`, `completed_at=now()`, `pending_operation=NULL`, and emitting `completed` audit event (never stranded in `kb_switched`!);
   - Step 2 (Skill + KB): Call `PlatformAPort.upload_and_activate`:
     - Explicit terminal failure → auto-rollback BWD snapshot (`old→FALSE` then `target→TRUE`), mark `rolled_back_auto`, `pending_operation=NULL`;
     - Timeout / lost response → call `PlatformAPort.get_active_version`:
       - Confirmed active target version **AND matching `active_enterprise_bundle_sha256`** → call shared finalizer (`activated_at`, `status='completed'`, `pending_operation=NULL`, **NEVER rollback BWD**);
       - Confirmed still old version **AND `in_flight=False`** (`timeout_and_old_not_in_flight`) → auto-rollback BWD, mark `rolled_back_auto`, `pending_operation=NULL`;
       - Query fails/times out, OR old version has `in_flight=True`, OR version matches name but digest mismatches, OR unexpected third version → keep `pending_operation` persisted and transition to **`PENDING_MANUAL_CONFIRM`** (persistent DB lock stays held!);
   - **Crash Resume (`POST /api/v1/releases/{release_id}/resume`)**: if worker dies right after writing `kb_switched`, re-entering by `release_id` reads `pending_operation`, queries Platform A, and completes or pauses cleanly at `PENDING_MANUAL_CONFIRM`;
   - **Idempotent Manual Confirm (`POST /api/v1/releases/{release_id}/manual-confirm`)**: validates action strictly against persisted `pending_operation (activate | rollback)` using conditional `UPDATE ... WHERE status = 'PENDING_MANUAL_CONFIRM'`;
   - **Post-Release & Rollback Workbench Sync (Layer 4 `apps/worker`)**: when any release reaches `completed`, `apps/worker` calls `workbench.facade.mark_released(release_id, proposal_ids, activated_at)` (moving proposals → `released`, patterns → `released_observing` with `observation_started_at = activated_at`); on completed rollback, calls `workbench.facade.revert_released(...)`.
3. **Release Read Endpoints & 2-Week Live Observation (`GET /api/v1/releases`, `GET /api/v1/releases/active`, `GET /api/v1/releases/{release_id}`, `GET /api/v1/releases/{release_id}/live-observation`)**:
   - Attributes tasks by task-level `release_id` (including `bwd_snapshot_id IS NULL`), deduplicates by production `healing_tasks.lineage_id`, anchors net exposure days & ±30 min transition window on `releases.activated_at`, flags mismatches outside ±30 min, and reports unqueried ratio & low-sample warning.

## Explicitly Out of Scope
- Do NOT build a complex distributed compensation state machine or background reconciliation daemon.
- Do NOT build MR scheduler admission delay queues.

## Acceptance Criteria & Verification Scenarios
- [ ] **`ANTI-04` Automated Integration Test Passes**:
  1. `timeout_but_activated` (matching digest) → completes cleanly, BWD stays on target, `workbench.facade.mark_released` transitions proposals → `released` & patterns → `released_observing`;
  2. `timeout_and_old_not_in_flight` (`active=old, in_flight=False`) → auto-rolls back BWD (`rolled_back_auto`), releases lock;
  3. `timeout_and_in_flight_old`, `timeout_and_digest_mismatch`, `timeout_and_query_fails`, `timeout_and_third_version` → BWD NOT rolled back, `status='PENDING_MANUAL_CONFIRM'`, `pending_operation='activate'`;
  4. **Worker crash at `kb_switched` & restart concurrency tests**: (a) while Release #1 is in `PENDING_MANUAL_CONFIRM` or `kb_switched`, Release #2 is rejected by `idx_releases_single_open`; (b) calling `/resume` recovers cleanly by querying Platform A; (c) concurrent rollback + new release conflict cleanly on `idx_releases_single_open`; (d) rollback pausing in `PENDING_MANUAL_CONFIRM` persists `pending_operation='rollback'` and resumes accurately;
  5. **Idempotent double-click manual confirm**: calling `/manual-confirm` twice returns clean idempotent result;
  6. Concurrent in-flight task reading KB with pinned `BWD_SNAPSHOT_ID` continues consuming the exact same snapshot across rounds while a new release activates.
- [ ] Pure-KB releases (`is_kb_only`, `kb_cold_start` with `expected_old_snapshot_id=NULL`, `kb_emergency_disable`) immediately reach `status='completed'` with non-null `activated_at` and free the lock; **`kb_emergency_disable` test disabling item A while also editing item B is rejected**; **non-standard (`is_standard_release=False`) batch is rejected for `standard` release even when `gate_status='PASS'`**; post-gate digest drift invalidates `standard` release; non-reviewer write returns `403`.
- [ ] Live observation test verifies a repeated production family (`healing_tasks.lineage_id`) never converted to eval and never querying KB (`bwd_snapshot_id=NULL`) is accurately attributed and deduplicated to 1 lineage family, using `activated_at` for net exposure days and out-of-window mismatch alerts.
- [ ] `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report including `tests/integration/test_anti_04.py`, stale-gate rejection, rollback start-state mismatch, and live observation tests.
2. Seeded rich release demo history in `scripts/seed_demo.py` (**4 realistic releases**: `rel-001` cold start, `rel-002` standard release with full 2-week live observation trend curve, `rel-003` rolled-back rehearsal record, plus 1 ready `PASS` batch waiting for live presenter click of「批准并发布」) AND mock-only `GET/POST /api/v1/dev/mock-faults` (**strictly `404` when `BWD_ADAPTER_MODE=enterprise`**) wired via `bwd.apps.bootstrap` to toggle `PlatformAMock` fault modes live during demos.
3. Submit `12` as `in_review` in this ticket and `tasks/STATUS.md` and stop for three-way acceptance.

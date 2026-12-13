# 11c: Pre-Release Cross-Module Hardening (KB Snapshot Gate, Graph Title Auth, Late-Ingest Guard & Ops Config) (M4)

- **Milestone**: M4 · Skill Evolution Workbench & Release
- **Blocked by**: `11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/ports.md` (§1), `contracts/api.md` (§3, §4, §5), `docs/architecture.md`, `tasks/11a-multi-skill-registry-schema-and-tiered-eval.md`, `tasks/11b-multi-skill-workbench-s8-and-demo-seed.md`

## What to Build
Close the 3 cross-module P1 gaps and 3 small operational hardening items surfaced during the pre-`12` architecture review — **strictly zero changes to database schema (`contracts/db`, `kernel/models`, `alembic`), zero changes to `domains/kb/`, and zero changes to `ports/platform_a.py`**:

1. **Evaluation Paired Gate — Frozen KB Snapshot Consistency (`domains/evaluation/`)**:
   - In `attempts.py` / `reconcile.py`, enforce that every `bwd-kb` entry in `run.actual_case_sources` matches the batch's frozen arm snapshot (`manifest.baseline_snapshot_id` for baseline runs, `manifest.candidate_snapshot_id` for candidate runs):
     - If an arm has a frozen snapshot and any `bwd-kb` entry in `actual_case_sources` has a missing/blank or mismatched `snapshot_id` — OR if an arm has `frozen_snapshot_id is None` yet a run reports a `bwd-kb` `snapshot_id` — mark the run's version/snapshot binding invalid (`INCONCLUSIVE` reason e.g. `KB_SNAPSHOT_MISMATCH` or `VERSION_MISMATCH`), ensure the run's reconciled `eval_verdict` is NOT `PASS`, and ensure it contributes **0** to per-entry passing coverage and blocks Gate `PASS`.
     - Cleanly preserve valid non-BWD cases: empty `actual_case_sources` (`unqueried`) and non-generic `corp-wiki`-only runs are NOT flagged as BWD snapshot mismatches (retaining existing `corp-wiki` live-revision drift handling and generic-sample `GENERIC_KB_SCOPE` `BLOCK` rules).

2. **KB Graph Dynamic Pattern Title Authorization & Multi-Skill Resolution (`apps/api/kb_tools.py` + `domains/workbench/facade.py`)**:
   - Without modifying `domains/kb/`, pass the authenticated (and request-narrowed) `TrustedCallerIdentity` into `workbench.facade.pattern_titles(engine, ids, caller=...)`.
   - Resolve each referenced `pattern_id` by its own actual `skill_id` (removing the hardcoded `DEFAULT_SKILL` assumption), enforcing BOTH `caller.can_read(skill.access_scope)` AND caller product/project visibility (`skill_scope.visible_catalog`) on that pattern's family; follow soft-merges to the surviving pattern's current dynamic title ONLY when the caller is authorized to view it, and otherwise fall back cleanly to the KB snapshot's original `PAT-*` anchor title (zero cross-product / cross-Skill dynamic title leakage).
   - Replace deprecated SQLAlchemy `Result.tuples()` usage in `domains/workbench/facade.py` so `make test` runs with **0 `SADeprecationWarning`s**.

3. **Collector Late-Arriving Un-Explicit Task Routing Guard (`domains/collector/_internal/ingest.py` + `contracts/ports.md`)**:
   - Preserve immutable pinning for already-ingested tasks and preserve normal ingestion for tasks with explicit `BaTaskBundle.skill_id`.
   - When ingesting a **new** task with `BaTaskBundle.skill_id is None`: check all bindings (both `active` and `inactive`) on `task.entry_scenario` whose scope covers `(product_id, project_id, primary_repo_id)`; if any matching binding changed strictly after the task's execution reference timestamp (`ref_ts = task.task_finished_at or task.task_started_at`) and at or before `task.ba_updated_at` (`ref_ts < binding.updated_at <= task.ba_updated_at`), reject the page with `ConflictError` before advancing `sync_cursors` (requiring BA to supply explicit `skill_id` instead of guessing a post-execution route).
   - Normal real-time tasks (`binding.updated_at <= ref_ts`) and existing historical fixture/seed tasks (`ba_updated_at < binding.updated_at`) continue resolving cleanly without regression.

4. **Incremental `scan_archived` Avoiding Full-Table S3 Re-Scans (`domains/evaluation/` + `domains/collector/facade.py`)**:
   - Keep `scan_archived()` incremental under the same `RULE_VERSION` by persisting a watermark cursor in `public.sync_cursors` (keyed by `RULE_VERSION`, e.g., `evaluation.scan_archived:{RULE_VERSION}`), skipping unchanged previously scanned archived tasks (0 redundant S3 reads) while picking up newly archived tasks and existing tasks whose evidence/diffs updated after the watermark.
   - Bumping `RULE_VERSION` starts a fresh watermark so all archived tasks are rescanned once under the new rules.
   - Do **not** advance the watermark past a task whose S3 diff read failed transiently, preserving Ticket `09`'s breakpoint-recovery guarantee.

5. **Configurable Weekly Audit Sampling Cap (`kernel/settings.py`, `.env.example`, `domains/workbench/`)**:
   - Add `BWD_WEEKLY_AUDIT_CAP` (`int >= 1`, default `20`) and `BWD_WEEKLY_AUDIT_CAP_MODE` (`"per_skill" | "global"`, default `"per_skill"`) to `Settings` and `.env.example`.
   - `per_skill` preserves the existing per-Skill weekly cap; `global` shares one `BWD_WEEKLY_AUDIT_CAP` budget across all active Skills for the same UTC week (deterministic risk-first / round-robin allocation across active Skills so total sampled cards across all Skills in that week never exceed `BWD_WEEKLY_AUDIT_CAP`).

6. **Reserved `"all"` Skill ID & `WORKBENCH_LOCK` Timing Telemetry (`kernel/skills.py`, `domains/workbench/_internal/facts.py`)**:
   - Add `"all"` to reserved `RegistryId` segments so creating a new Skill or binding with `skill_id="all"` is rejected (`422`), while preserving `11a`'s read-compatibility guarantee for any legacy DB row already stored with a reserved ID.
   - Add structured warning logging on `WORKBENCH_LOCK` wait/hold duration exceeding configurable `BWD_WORKBENCH_LOCK_WARN_MS` (default `5000` ms, documented in `.env.example`) without splitting the Phase 1 lock.

## Explicitly Out of Scope
- Do NOT implement `domains/release/` (Ticket `12`), do NOT modify `domains/kb/`, do NOT add DB tables/columns/migrations, and do NOT split `WORKBENCH_LOCK` (deferred to E1 real-Agent integration).

## Acceptance Criteria & Verification Scenarios
- [ ] **KB Snapshot Consistency Gate**: mutating candidate (or baseline) `actual_case_sources` BWD `snapshot_id` away from the batch's frozen snapshot blocks Gate `PASS` (`INCONCLUSIVE`, candidate verdict ≠ `PASS`, 0 entry pass coverage); matching frozen snapshots, empty `actual_case_sources`, and valid non-generic `corp-wiki` runs continue passing as expected.
- [ ] **KB Graph Pattern Title Isolation & Multi-Skill Support**: `POST /api/v1/kb/tools/graph` returns live dynamic titles (following soft-merge) for authorized patterns belonging to both default and non-default Skills, while falling back to the snapshot's original `PAT-*` anchor title when the caller lacks product/project or Skill `access_scope` permission; `make test` reports **0 warnings**.
- [ ] **Late-Arriving Un-Explicit Task Guard**: a late-arriving task (`skill_id=None`, `task_finished_at < binding.updated_at <= ba_updated_at`) across either a newly added binding or a deactivated binding raises `ConflictError` and rolls back the page cursor with 0 rows committed; supplying explicit `BaTaskBundle.skill_id` succeeds (`ba_explicit`); normal tasks and all existing collector/seed tests stay green.
- [ ] **Incremental `scan_archived`**: second run over unchanged archived tasks performs **0 S3 `get_bytes` calls**; newly archived tasks, delayed diff updates, `RULE_VERSION` bumps, and retry after transient S3 failure are all scanned cleanly.
- [ ] **Configurable Audit Cap**: `per_skill` caps each active Skill at `BWD_WEEKLY_AUDIT_CAP`; `global` caps total sampled cards across multiple active Skills in the same UTC week at `BWD_WEEKLY_AUDIT_CAP` with deterministic multi-Skill distribution.
- [ ] **Reserved `"all"` ID & Lock Telemetry**: registering `skill_id="all"` returns `422` while legacy read paths remain non-500; slow `WORKBENCH_LOCK` wait/hold emits structured warning log.
- [ ] Zero diff on `contracts/db`, `kernel/models`, `alembic`, `domains/kb`, `ports/platform_a.py`; all hand-written changed source files ≤ 350 lines; `make arch-check`, `make openapi`, `make web-verify`, `make test` (0 warnings) ALL pass.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/11c/`** (`rework-N/` if needed): `README.md`, `files.txt`, `source-lines.log`, `schema-zero-diff.log`, `kb-zero-diff.log`, `platform-a-zero-diff.log`, `red.log` vs `targeted.log`, `arch-check.log`, `openapi.log`, `web-verify.log`, and `test.log` (showing **0 warnings**).
2. Submit `11c` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

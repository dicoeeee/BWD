# 04: Collector T+0 BA Ingestion, 4-Layer Storage & 6-Chapter Report Parser (M1)

- **Milestone**: M1 · Shared Engineering Data Collector
- **Blocked by**: `03: External Ports, Fault-Injectable Mocks, icode Bridge & Contract Tests`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§0, §1), `contracts/enums.md` (§0, §1), `contracts/ports.md` (§1, §8), `contracts/api.md` (§2), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§2)

## What to Build
Implement the T+0 half of `domains/collector/` (exposed exclusively via `facade.py`; private code under `_internal/`), periodic Celery beat sync task, and scoped FastAPI audit read endpoints:
1. Pull updated self-healing task bundles via `BaPlatformPort.list_updated_tasks(cursor, limit=200)`, persisting the cursor in **`sync_cursors` (`job_name='collector.sync_ba'`) ONLY after committing the full page** (surviving restarts!), and download private artifact streams via `BaPlatformPort.fetch_artifact_bytes`, archiving into `ObjectStoragePort` (S3/MinIO) and PostgreSQL 4-layer tables.
2. Populate canonical production **`lineage_id`** via `kernel.digests.compute_lineage_id` (Priority 1 MR → Priority 2 normalized FP → `lin_unk_<task_id>`) on every `healing_tasks` row.
3. Preserve all multi-round facts without overwriting earlier rounds; natively support pre-BWD Wiki-era records (`release_id=None`, `bwd_snapshot_id=None`, `case_source_type='corp_wiki'`), independent task-level `release_id` recording even when `bwd_snapshot_id IS NULL`, optional `repro_env_meta`, and `diff_extract_status`.
4. **Timeout missing-report tolerance**: allow `timeout_30m` rounds missing `analysis-fix.md` to archive cleanly (`report_missing=True, agent_report_outcome=None`), and re-ingest idempotently when BA bumps `ba_updated_at` upon receiving delayed reports days later.
5. **6-Chapter Report Parser**: parse `analysis-fix.md` into structured chapters, extracting `agent_report_outcome` (`local_verified | repair_advised | unresolved`), multi-failure-object `round_classifications`, and fallback `round_attempts`.
6. Register idempotent periodic Celery beat job (`collector.sync_ba`) in `apps/worker/` with retry & duplicate-trigger safety; expose `POST /api/v1/collector/sync/ba`, `GET /api/v1/audit/tasks`, and `GET /api/v1/audit/tasks/{healing_task_id}` (scoped by `AuthIdentityPort` trusted `allowed_products / allowed_projects`).

## Explicitly Out of Scope
- Do NOT implement T+3~7+ MR backfill or S2 signal tagging yet (Ticket 05).
- Do NOT expand collection to non-self-healed manual MRs.

## Acceptance Criteria & Verification Scenarios
- [ ] **Cursor pagination & delayed report tests**: (1) 201 tasks sharing identical `ba_updated_at` paginate across 2 pages with 0 dropped records; (2) an old task whose missing report arrives 2 days later (bumping `ba_updated_at`) is re-discovered and updated idempotently.
- [ ] Wiki-era task (`release_id=None, bwd_snapshot_id=None, case_source_type='corp_wiki'`) ingests cleanly; DB constraints reject `"wiki"` or `unqueried` with non-null snapshot.
- [ ] `/api/v1/audit/tasks*` enforces `AuthIdentityPort` scoping (1 authorized `200` + 1 unauthorized cross-product `403/404` test); Celery periodic task duplicate-trigger test is idempotent.
- [ ] `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` report covering 4-layer ingestion, idempotent backfill of missing reports, Wiki-era null handling, and 6-chapter parser edge cases.
2. Updated `contracts/api/openapi.json` + `make arch-check` output.
3. Update `tasks/STATUS.md` marking `04` as `done`.

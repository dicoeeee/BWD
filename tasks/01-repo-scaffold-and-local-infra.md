# 01: Repository Scaffold, Local Infra & Architecture Guardrails (M0)

- **Milestone**: M0 · Foundation
- **Blocked by**: None (can start immediately)
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `docs/architecture.md`, `contracts/api.md` (§1)

## What to Build
Initialize the clean dual-app Monorepo scaffold (`backend/` + `web/`) with one-command local infrastructure, minimal settings & `/readyz` probes wired via the single composition root `bwd.apps.bootstrap`, and ALL 6 executable architectural boundary checks so every subsequent ticket runs inside strict guardrails:
1. `docker-compose.yml` running pinned offline-friendly container images (`pgvector/pgvector:0.8.0-pg16`, pinned `redis:7.4-alpine`, pinned `minio/minio` & `minio/mc` tags creating bucket `bwd-artifacts`), plus `.env.example` documenting every adapter/env switch from `docs/architecture.md`.
2. `backend/` initialized with `uv` (`pyproject.toml`), empty 4-layer package structure (`kernel`, `ports`, `adapters/{mock,local_agent,enterprise}`, `domains/{collector,kb,evaluation,workbench,release}/{facade.py,_internal/}`, `apps/{bootstrap.py,api,worker,cli}`), minimal `kernel/settings.py` + `kernel/logging.py`, minimal PG/Redis/MinIO connectivity probes wired strictly through `bwd.apps.bootstrap`, FastAPI app exposing `GET /healthz` (`200`) and `GET /readyz` (**`200` when ready, `503` when degraded**), and executable architecture guards (`import-linter` + `grimp` pytest guard `backend/tests/arch/test_layer_boundaries.py`) enforcing all 6 rules in `docs/architecture.md` (top-down layers; `adapters ↛ domains/apps`; `ports ↛ adapters`; ONLY `bwd.apps.bootstrap` directly imports `adapters` — blocking `apps.api → apps.helpers → adapters`; cross-domain imports hit ONLY `facade.py`, never `_internal/`; domain order `{release, workbench} > evaluation > {kb, collector}`; `apps.cli` pure lightweight HTTP client without ORM/ONNX/bootstrap).
3. `web/` initialized with `pnpm` (pinning exact Node 22 LTS, `pnpm`, and Vite 6 patch versions + React 19 + TypeScript + Tailwind CSS v4 + ESLint `eslint-plugin-boundaries` enforcing `app → features → components → api/lib` and zero cross-feature imports + Playwright config noting offline Chromium & Linux CJK font requirement).
4. Root `Makefile` exposing `make up`, `make down`, `make api-dev`, `make db-upgrade`, `make db-migrate`, `make seed`, `make demo` (one-command local full-stack launcher: `up` → `db-upgrade` → `seed` → FastAPI + Celery Worker + Vite Web on `http://localhost:5173`, with helpful preflight check reminding Mac users to run `colima start --cpu 4 --memory 6` if Docker daemon is stopped), `make demo-reset` (truncate/re-seed rich demo data), `make arch-check`, `make test`, `make openapi`, `make web-verify` *(in Ticket 01, `make web-verify` runs `tsc --noEmit` and `pnpm build`; Playwright 6-screenshot specs start from Ticket `13`)*.

## Explicitly Out of Scope
- Do NOT create business domain logic, full DB tables (Ticket 02), or UI pages (Tickets 13–16).
- Do NOT load external CDN fonts or Google Fonts in `web/`.

## Acceptance Criteria & Verification Scenarios
- [ ] `make up` brings up healthy PG (`pgvector`), Redis, and MinIO containers; starting API via `make api-dev` serves `GET /healthz` (`200`) and `GET /readyz` (`200` when all healthy; **`503` with degraded status JSON when any dependency is unreachable**).
- [ ] `make arch-check`, `make test` (covering `/healthz`, `/readyz` 200 & 503 degraded probe, and `tests/arch/`), `make openapi`, and `make web-verify` (`tsc` + `pnpm build`) all pass cleanly.
- [ ] **All 5 negative guardrail checks verified (and reverted afterward)**:
  1. Direct `apps.api → adapters.*` fails `make arch-check`;
  2. Indirect bypass `apps.api → apps.helpers → adapters.*` fails `make arch-check`;
  3. Cross-domain import into `domains.kb._internal.*` fails `make arch-check`;
  4. Reverse domain import (`domains.evaluation → domains.workbench.facade`) or `adapters → domains` fails `make arch-check`;
  5. Cross-feature frontend import (`features/kb → features/workbench`) fails `make arch-check`.
- [ ] `uv.lock` and `pnpm-lock.yaml` are generated cleanly.

## Mandatory Codex Deliverables
1. Summary of created directories, pinned image/runtime versions, `Makefile` targets, and `import-linter` / `grimp` / ESLint boundary rules.
2. Command output logs proving `make up`, `/readyz` (`200` & `503`), `make arch-check` (pass + all 5 negative failures), `make test` (with pass count), `make openapi`, and `make web-verify` (`tsc` + `build`).
3. Update `tasks/STATUS.md` marking `01` as `done` with verification notes.

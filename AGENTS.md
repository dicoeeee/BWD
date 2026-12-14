# BWD Repository Agent Guide (`AGENTS.md`)

> Single entry point for Codex and any coding agent working in this repository. Keep every edit aligned with the contracts, strict unidirectional layers, and Phase 1 scope below.

## 1. Context Pointers (Read Before Touching That Area)

- **Changing module layout, imports, DI wiring, or external adapters** → read `docs/architecture.md`
- **Adding or editing DB tables, migrations, statuses, or DTO fields** → read `contracts/db/schema.sql` and `contracts/enums.md`
- **Implementing or modifying an external system integration or mock** → read `contracts/ports.md`
- **Adding or editing FastAPI routes, CLI/MCP tools, or frontend API calls** → read `contracts/api.md`
- **Building or modifying any page, graph, diff viewer, or chart in `web/`** → read `web/DESIGN_SYSTEM.md`
- **Picking the next task or recording completion** → read `tasks/STATUS.md` and the single target ticket in `tasks/NN-*.md`
- **Needing product rationale or edge-case policy detail** → consult only the cited section in `01_phase1_design/` (never load all four design docs unless the ticket explicitly requires it)

## 2. Locked Tech Stack

- **Backend (`backend/`)**: Python 3.12+, `uv`, FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic, PostgreSQL 16 (`pgvector`), Redis + Celery, `pytest`, `ruff`, `mypy`, `import-linter`
- **Frontend (`web/`)**: React 19, TypeScript, Vite 6, React Router v7, `pnpm`, Tailwind CSS v4, `shadcn/ui`, `lucide-react`, **AntV G6 v5** (`@antv/g6`), `@git-diff-view/react` (Shiki), `@tanstack/react-table`, `@tanstack/react-query`, `openapi-typescript`, `echarts`, `react-markdown` + `remark-gfm`, Playwright

## 3. Architectural Invariants (Non-Negotiable)

1. **Strict unidirectional layers in both apps** (verified by `make arch-check`):
   - `backend/`: `apps/` → `domains/` → `ports/` → `kernel/`. From outside `adapters/`, **only `backend/src/bwd/apps/bootstrap.py`** (and `tests/`) may directly import `adapters/` (blocking both direct `apps.api → adapters` and bypass chains like `apps.api → apps.helpers → adapters`); `domains/` has zero direct or transitive dependency on `adapters/`; `adapters/` never imports `domains/` or `apps/`; `ports/` never imports `adapters/`; `apps/cli/` is kept as an empty reserved stub (and by arch guard must never import `bootstrap`, `domains`, SQLAlchemy, or ONNX).
   - `web/`: `src/app/` → `src/features/` → `src/components/` → `src/api/` & `src/lib/`.
2. **Deep, isolated domain modules**:
   - Five backend domains: `collector`, `kb`, `evaluation`, `workbench`, `release`. Each exposes one small public `facade.py` and keeps private code under `domains/<x>/_internal/`. Cross-domain code imports only another domain's `facade.py` (following `{release, workbench} > evaluation > {kb, collector}`) or `kernel/` types, never `_internal/` modules.
   - Five frontend features: `overview`, `kb`, `workbench`, `evaluation`, `audit`. Sibling features do not import each other's internals.
   - Keep each source file focused (target ≤ 350 lines) and each module cohesive (5–8 files).
3. **External systems belong exclusively in `ports/` + `adapters/`**:
   - All interactions with **BA**, **Code Host / MR Git**, **Platform A**, **Existing Eval Service**, **Corp Wiki**, **Local Headless/ACP Coding Agent (`icode` / enterprise agent)**, **S3/MinIO**, **KB Git Hosting**, **SSO/Auth**, and **Skill Eval Harness** sit behind `backend/ports/` with interchangeable `backend/adapters/mock/` and `backend/adapters/enterprise/` implementations.
   - **Zero coupling to the MR pipeline shell script**: validate enterprise file-change manifests locally via a declarative validator inside `domains/evaluation/`.
   - **Embedding and Cross-Encoder reranking live inside `domains/kb/`** as local in-process models (`BAAI/bge-small-zh-v1.5` `vector(512)` + `BAAI/bge-reranker-base`, with a 512-dim deterministic unit stub for fast CI), not in top-level external `adapters/`.
4. **Single source of truth for schemas and types**:
   - Canonical enums and table names come strictly from `contracts/enums.md` and `contracts/db/schema.sql`.
   - Frontend types come strictly from generated `web/src/api/schema.d.ts` via `contracts/api/openapi.json`; never hand-duplicate backend payload types.
5. **Air-gapped enterprise readiness**:
   - Read all URLs, paths, credentials, and adapter switches from environment variables via `kernel/settings.py` (documented in `.env.example`).
   - Bundle frontend fonts/icons locally or use system font stacks; never reference external CDNs.

## 4. Phase 1 Scope Guardrails (Stay Lean)

Build exactly what Phase 1 specifies and **explicitly skip** deferred complexity:
- Skip fine-grained approval RBAC (enforce physical multi-repo + trusted `access_scope` + `ai_access` + `status` read isolation instead).
- Skip complex distributed release compensation state machines (on Platform A timeout where query also fails or returns a third version, hold the lock in `PENDING_MANUAL_CONFIRM` and alert engineers).
- Skip MR scheduler admission delay queues during release windows.
- Skip re-applying candidate Diffs to a fresh clean repo for a second full build on `must_fix` MR samples (verify full build pass + exact modified-file-set equality against the parsed manifest).
- Skip per-sample hand-written business oracle scripts for `must_fix`.
- Skip historical snapshots of dynamic `ProblemPattern` display attributes and skip snapshotting reranker model/ranking configs.
- Skip offline Dev/Holdout dataset split enforcement (keep `split='regression'` column reserved).
- Skip in-repo Python `bwd kb` CLI and MCP server implementation (this repository delivers the `/api/v1/kb/tools/*` HTTP endpoints & OpenAPI schema; standalone CLI/MCP client is deferred to a separate repository in a single-binary stack such as Go/Rust, leaving `apps/cli/` as an empty reserved stub).
- Skip v1.1 KB extras during v1.0 (`Domain Atlas`, `human AI Q&A`, `offline pack`, `runtime stale_alert cron`).

## 5. Standard Commands (`Makefile`)

Always verify through the repository `Makefile` rather than ad-hoc scripts:
- `make up` / `make down` — Start/stop local PG (`pgvector`), Redis, MinIO
- `make api-dev` — Start local FastAPI dev server (`uvicorn bwd.apps.api.main:app`)
- `make db-upgrade` — Run Alembic `upgrade head` on the active working database (safe for existing data; enterprise deployment uses upgrade-only)
- `make db-migrate` — Run Alembic `upgrade head → downgrade base → upgrade head` round-trip check against a **dedicated scratch database** (`bwd_migrate_test`), never dropping working data
- `make seed` — Populate rich demo dataset into PG, MinIO, and local bare Git repos (under gitignored `.local_runtime/`)
- `make demo` — One-command local full-stack demo: `up` → `db-upgrade` → `seed` → start FastAPI + Celery Worker + Vite Web (`http://localhost:5173`)
- `make demo-reset` — Cleanly reset and re-seed the rich local demo dataset for repeatable live demos
- `make arch-check` — Run `import-linter`, `grimp` boundary guard (`pytest tests/arch/`), `ruff`, `mypy`, and frontend ESLint boundary checks
- `make test` — Run full backend unit + contract + integration test suite (`pytest`)
- `make test-affected` — Incremental backend tests for local changes (`BASE_REF=<ref>` for branch changes); reuses `11d` parallel runner and falls back conservatively to full suite. See [docs/test-affected.md](docs/test-affected.md).
- `make test-parallel` — Optional full backend run with six workers (`TEST_WORKERS=2` overrides). Use the locked environment and healthy local PG, Redis and MinIO. Unset pytest filters. Logs and reports live in `.local_runtime/parallel/run-*/`, successful timings in `.local_runtime/parallel/times.json`. Keep `make test` for serial sign-off and targeted `PYTEST_ARGS`.
- `make openapi` — Export `contracts/api/openapi.json` and regenerate `web/src/api/schema.d.ts`
- `make web-verify` — Run `tsc --noEmit`, `pnpm build`, and (from Ticket `13` onward) Playwright screenshot & console-error checks

## 6. Workflow & Mandatory Completion Deliverables

1. Work **strictly one ticket at a time** from `tasks/`, verifying all `Blocked by` tickets are `done` in `tasks/STATUS.md`. **STOP immediately after finishing that single ticket** — never auto-start the next ticket before 3-way acceptance sign-off!
2. Write failing tests (especially contract tests and `ANTI-01`–`ANTI-04` red-line tests) before finalizing implementation.
3. A ticket is ready for **3-way acceptance (`in_review`)** only when every deliverable below is produced and verified:
   - **Backend tickets**: `make arch-check` passes, `make test` passes (with exact command + pass count), `make db-migrate` scratch round-trip passes if schema changed, `make openapi` updated if HTTP routes changed.
   - **Frontend tickets**: `make web-verify` passes with **0 console errors, 0 uncaught page errors, 0 HTTP 5xx**, AND **6 Playwright screenshots** saved under `artifacts/acceptance/<ticket-id>/` covering `1440x900` light mode, dark mode, 2 key interactive states, real empty state, and `?embed=1` mode.
   - **Handoff & Tracking**: Update `tasks/STATUS.md` status to **`in_review`** (NOT `done` — only human/3-way sign-off flips `in_review` → `done`) with exact verification commands, pass counts, changed file summary, and artifact paths. Keep changes cleanly reviewable via `git diff` against the previous signed-off commit.

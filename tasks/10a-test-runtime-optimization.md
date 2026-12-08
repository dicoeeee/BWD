# 10a: Backend Test & Verification Runtime Optimization (`chore/test`)

- **Milestone**: M4 (Engineering Efficiency Checkpoint — inserted after `10`, before `11`; `01`–`16` numbering unchanged)
- **Blocked by**: `10: Workbench Attribution Cards, Fingerprint Reuse & Scheme-3 Pattern Library` (`main@32a4c80`)
- **Status**: `done`
- **Context to Read**: `AGENTS.md`, `Makefile`, `backend/pyproject.toml`, `backend/tests/conftest.py`, `backend/tests/kb_fixtures.py`, `backend/tests/contracts/conftest.py`, `backend/tests/test_demo_seed.py`, `backend/tests/workbench/test_rework_seed.py`, `backend/tests/kb/test_seed_baseline.py`, `backend/tests/kb/test_seeded_tool_smoke.py`, `backend/tests/evaluation/test_rework_cost_wiki_seed.py`, `backend/tests/evaluation/test_demo_pool.py`

## Baseline (Frozen on Signed-Off Ticket `10` · `main@32a4c80`)
- Full `make test`: **`772 passed, 1 skipped`** (`756.26s` / `12m36s`; sole skip is optional live iCode smoke test controlled by `BWD_RUN_LIVE_ICODE_SMOKE`).
- Static hotspots: ~30 full-history + 1 slim `seed_demo.py` invocations, ~180 per-test `alembic upgrade head` migrations, ~78 `Repos` Git initializations (~1,170 `git` subprocesses), and per-object MinIO deletion in two fixtures.

## What to Build
Optimize backend test setup/fixture runtime with **zero new third-party dependencies** (`pyproject.toml` / `uv.lock` untouched), **zero business-code changes** (`backend/src/` untouched), **zero schema/contract drift**, and **zero coverage loss**:

1. **Freeze Exact Baseline Inventory & Profile First**:
   - On the unmodified baseline commit, run `make test PYTEST_ARGS='--durations=0 --durations-min=0 -rs'` (recording outer `make test` wall clock), plus save the **full sorted `pytest` node-ID list** and exact identity/reason of the sole skipped test under `artifacts/acceptance/10a/`.
   - Summarize cumulative `setup` / `call` / `teardown` duration by test domain (including 600-task fixture `flush()`, `make kb-ci` subprocesses, and offline ONNX loading) before tuning.
2. **Explicit Per-Test `BWD_FIXTURES_DIR` Slimming (Never Global, No Production Bypass Flags)**:
   - Keep `scripts/seed_demo.py`, `make seed`, `make demo`, and `make demo-reset` output & behavior **100% unchanged**.
   - **Retain FULL 363-task history** on:
     - Full seed idempotency / repeat / `--reset` sequence in `test_demo_seed.py` (first seed via real `make seed` into isolated DB/bucket/Git dir; preserve `--check-config` CLI tests) — **and tighten explicit automated assertions** to verify exact `363` tasks, `409` rounds, `363` MRs, 5-week distribution, `49` KB members, `8` patterns, `363` attribution cards, `5×20` sampled cards, `96` frozen eval samples, and `demo-gate-09 == PENDING_REVIEW` (leaving generic product-contract sampling tests at `15–20`);
     - `test_sync_after_seed…` (365 synced rows on initial & post-reset seed);
     - `test_seed_after_ba…` (exact 360 historical MR ID set + 14 rule hits + repair idempotency).
     - Leave `tests/evaluation/test_finding_review.py` untouched.
   - **Controlled multi-week subset** (verified empirically because `collector_history.py` PRNG shifts IDs when week sizes change):
     - `test_seed_completes_partial_history…`: retains ≥ 1 `ACCEPTED_CLICK` (`1.0` similarity) non-hit record + 2 rule-hit records;
     - `tests/workbench/test_rework_seed.py`: verified multi-week subset that still produces `8` initial patterns, non-zero frequencies, `len(derived) >= 2` real derived patterns on `run_week(WEEK)`, non-demo member preservation, orphan cleanup, double `--reset`, and W52→reset restoration.
   - **No-history copy** (**delete `collector_history.json`** — NEVER write an empty file or `{}`, which fails loader validation; use sibling directories for fixtures and Git target; keep real HTTP / `kb-benchmark` / 192-execution / other-batch assertions):
     - `tests/kb/test_seed_baseline.py` (per-test writable copy since it edits `CASE-0001.md`);
     - `tests/kb/test_seeded_tool_smoke.py`;
     - `tests/evaluation/test_demo_pool.py` (set `BWD_FIXTURES_DIR` **before** `eval_client` instantiates the app so HTTP & subprocess seed read the same input);
     - `tests/evaluation/test_rework_cost_wiki_seed.py`.
   - *(If profiling also warrants batching 600-task creation in `workbench_fixtures.py` or in-process seed calls for non-CLI tests, keep real distribution/two-run assertions intact and invalidate/respect `load_history()`'s path-based cache.)*
3. **Dedicated Read-Only Session PostgreSQL Migration Template (`backend/tests/conftest.py`)**:
   - Create a **dedicated, migration-only** template database `bwd_tpl_<uuid>` **once per pytest process/worker** (NEVER reuse the existing writable `migrated` fixture used by `gate_batch`!).
   - Commit migration, close borrowed `Connection`/`Session`, and call `engine.dispose()` so zero sessions remain on `bwd_tpl_<uuid>` before issuing `CREATE DATABASE ... TEMPLATE <tpl>` via an `autocommit` admin connection to `postgres`.
   - **`db_factory()` / `disposable_database()` MUST continue creating empty databases from `template0` by default**, preserving `tests/db/test_schema.py`, repeat-upgrade tests (`test_isolation.py`), `legacy_eval`-only contract DBs, dual physical eval DBs, and `make db-migrate`.
   - Register exact DB/bucket names created by the current process/worker and verify cleanup **only against that process's registry** (never global prefix checks or drops that disturb concurrent pytest processes). Verify teardown on migration failure, normal `KeyboardInterrupt`, and two concurrent pytest processes.
4. **Shared Session KB Bare Git Repository Template (Root `conftest.py` + `kb_fixtures.py`)**:
   - Build the 3 working trees (`bwd-kb-shared`, `bwd-kb-alpha`, `bwd-kb-beta`) and 3 bare repos **once per session** via root `conftest.py` (shared across `kb`, `integration`, `workbench`).
   - Each test receives an independent copy (`copytree` preserving permissions, no cross-copy hardlinks or external symlinks), rebinds `LocalBareGit(copy_root)`, and copies the `heads` dict.
   - Reuse repository Git env isolation (`bwd.adapters.git`) to isolate global Git config & hooks; strip any `remote`, `alternates`, or `gitdir` pointing back at the session template directory.
5. **Shared MinIO Batch Teardown (`tests/conftest.py` + `tests/contracts/conftest.py`)**:
   - Share one teardown helper across **both** `demo_targets` and `contracts/conftest.py::storage`, checking loopback hostname **before** `make_bucket`.
   - Recursively enumerate `DeleteObject` entries and pass to `remove_objects` (SDK batches up to 1,000), **fully consuming the returned error iterator** (reporting bucket, key, error code) and preserving direct list/request exceptions before `remove_bucket`.
6. **Lightweight Verification Workflow Hygiene (Pure Process Note)**:
   - Keep full `make test` mandatory before closing sign-off; intermediate rework rounds may run affected-domain targeted `pytest`.
   - `/tmp` isolated review copies may exclude caches/build dirs (`.mypy_cache`, `.ruff_cache`, `.pytest_cache`, `web/dist`) while **preserving untracked deliverable files and a working Git index** (required by `git ls-files --stage fixtures` in `tests/fixtures/test_sources.py`).

## Explicitly Out of Scope
- Do **NOT** add `pytest-xdist` or modify `backend/pyproject.toml` / `uv.lock` (keep offline air-gapped setup clean; reassess only if measured residual runtime still exceeds practical budget).
- Do **NOT** edit `backend/src/`, `contracts/db/schema.sql`, `contracts/enums.md`, `contracts/api/openapi.json`, `web/src/api/schema.d.ts`, or `alembic/`.
- Do **NOT** delete, skip, or weaken any existing test assertion.

## Acceptance Criteria & Verification Scenarios
- [x] **1:1 Node-ID Parity**: Every baseline test node ID from `main@32a4c80` (`772 passed, 1 skipped`, same unique skip identity & reason) is present and passes; newly added `10a` self-checks are reported separately.
- [x] **Exact Full-Seed & Migration Coverage**: Retained full 363-task seed test executes via real `make seed` and explicitly asserts `363` tasks, `409` rounds, `363` MRs, 5-week counts, `49` KB members, `8` patterns, `363` attribution cards, `5×20` sampled cards, `96` frozen eval samples, and `demo-gate-09 == PENDING_REVIEW`; `make db-migrate` passes.
- [x] **Template & Cleanup Self-Checks**:
  - Cloned DB asserts `current_database()`, Alembic `head`, `23 public + 4 legacy_eval` tables (excl. `alembic_version`), empty business rows, and extensions `vector` + `pg_trgm`;
  - Teardown leaves zero leaked DBs/buckets from the current run's registry (tested across migration failure, `KeyboardInterrupt`, and 2 concurrent pytest processes) and leaves working DB untouched;
  - Two copied `Repos` verify `A` mutating/pushing leaves `B` and the session template refs/content/permissions untouched, with no remote URL/alternates pointing at the template;
  - MinIO batch helper verifies empty bucket, multi-batch (`> 1,000` mocked/unit or batch boundary), and partial delete failure surfacing bucket/key/code.
- [x] **Measured Speedup Report**: Save before/after `--durations=0 --durations-min=0 -rs` + domain breakdown + outer wall-clock comparison in `artifacts/acceptance/10a/README.md`. Because the ~10 retained full-seed calls set a real floor, target eliminating all avoidable fixture overhead (**stretch goal `≤ 150s`**; report exact remaining top bottlenecks if higher rather than hard-promising `≤ 90s` before measuring).
- [x] **Diff & Guardrails**: `git diff` touches only test files/fixtures, `tasks/10a`, `tasks/STATUS.md`, and `artifacts/acceptance/10a/`; `make arch-check` passes.

## Mandatory Codex Deliverables
1. `artifacts/acceptance/10a/README.md` containing baseline vs optimized wall-clock + domain breakdown, baseline vs optimized node-ID diff summary, and command logs.
2. Submit `10a` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance (do NOT commit, mark `done`, or start Ticket `11`).

## 2026-12-08 签收记录

基线 `main@ee7f685`（零业务代码、零依赖、零表结构/契约改动）。全量 `make test` 外层墙钟从 **713.89s 降至 413.53s（-300.36s / -42.1%）**；Codex `/tmp` 独立复验 `439.62s`（`782 passed, 1 skipped`）、**773/773** 基线 node ID 与 **1,529/1,529** 显式断言逐项通过。随后按 Codex 复验的 2 项资源清理意见完成 `runtime_resources.py` 收口微调（建库/建桶前先登记进 `try/finally` 防 `SIGINT` 窗口漏登；正常退出恢复普通 `DROP DATABASE IF EXISTS` 保留 `ObjectInUse` 连接泄漏检测，异常/中断路径用 `WITH (FORCE)` 兜底），新增 3 项自检并通过增量实跑：`make arch-check` 全过、`tests/runtime` **13 passed (9.69s)**、`tests/db + test_weekly + test_finding_review` **92 passed (8.31s)**，总收集节点 **786**（773 基线 + 13 运行时自检）。

[验收报告与收口记录](../artifacts/acceptance/10a/README.md) · [逐例对照](../artifacts/acceptance/10a/node-parity.tsv) · [改动清单](../artifacts/acceptance/10a/files.txt)

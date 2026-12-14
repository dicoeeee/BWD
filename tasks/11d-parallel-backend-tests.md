# 11d: Parallel Backend Tests Within Six Minutes (`chore/test`)

- **Milestone**: M4 · Engineering efficiency, scheduled after `11c` and before [11e](./11e-incremental-backend-tests.md)
- **Blocked by**: `11c: Pre-Release Cross-Module Hardening` (`main@4f9cc23`, signed off)
- **Status**: `done`
- **Context to Read**: [AGENTS.md](../AGENTS.md), [Makefile](../Makefile), [pytest configuration](../backend/pyproject.toml), [shared fixtures](../backend/tests/conftest.py), [resource ownership](../backend/tests/runtime_resources.py), [concurrency checks](../backend/tests/runtime/test_concurrent_cleanup.py), [10a verification](../artifacts/acceptance/10a/README.md), [11c full run](../artifacts/acceptance/11c/rework-1/test.log)

## Goal and Baseline

Add an opt-in `make test-parallel` that completes the full backend suite in **≤ 360 seconds of wall time** on the reference machine. Keep `make test` serial for sign-off, order-dependent regressions and targeted runs with `PYTEST_ARGS`.

| Measurement | Time | Outcome |
| --- | ---: | --- |
| Signed-off 11c serial run, pytest time | 1054.93 s | 1086 passed, 1 skipped, 0 warnings |
| Local pilot, 6 workers taking 25 groups | 325.66 s | Same counts and skip |
| Local pilot, 6 groups balanced by measured duration | 316.82 s | Same counts and skip |

The pilots used a temporary runner on macOS arm64 with 10 host cores, 16 GiB RAM and a 4-vCPU Docker VM with about 5.8 GiB RAM. Both included collection, worker startup, teardown and result reconciliation. The pilots establish feasibility only. Measure the repository implementation independently.

The 11c inventory contains 1,087 distinct pytest node IDs. Its SHA-256 is `7af042976e2ca0271bfd89bb571982dbd2d665a6386d6b14db23562e3428415e` for sorted backend-relative IDs encoded in UTF-8, one per line with a final LF. The sole default skip is `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data` with reason `BWD_RUN_LIVE_ICODE_SMOKE=1`.

## What to Build

1. **Full-suite entry point.** Use the existing locked backend environment and Python standard library with pytest. Default to 6 concurrent workers and support a positive integer override such as `make test-parallel TEST_WORKERS=2`. Ticket 11d may add the command, prerequisites and log locations to [AGENTS.md](../AGENTS.md) §5. Preserve the §6 requirement to run serial `make test` for final sign-off and keep targeted `PYTEST_ARGS` on the serial path. A filter or inherited option must never silently turn a subset into a successful full run.
2. **Duration-based scheduling.** Collect current IDs through the same discovery rules as `make test PYTEST_ARGS='--collect-only'`. Estimate cost from setup + call + teardown. Assign the most expensive units first to the least loaded worker. Keep files together by default and split out the three long [full-history seed cases](../backend/tests/test_demo_seed.py) covering repeat/reset, sync after seed and seed after BA. They took 68.85, 83.97 and 59.24 seconds respectively in the first pilot. Preserve every parameterized case.
3. **Repeatable first run.** Provide deterministic initial weights or a fallback plan usable from a fresh checkout. Refresh local timing estimates only from a complete successful run. Ignore stale entries and give new or unmeasured tests a cost estimate. Timing data must never select which tests run. No dependency on a private pilot archive, absolute workstation paths or a preliminary serial run.
4. **Process isolation.** Reuse the 10a per-process migration template, disposable databases, unique MinIO buckets, private Git copies and exact-name cleanup checks. Give each run and worker separate temporary paths, logs and pytest cache state. On interruption, stop scheduling, propagate cancellation, wait for child teardown and report any leaks or incomplete cleanup. Preserve other runs and the working database.
5. **Verifiable outcomes.** Reconcile planned, collected and executed IDs with multiplicity. Record each worker's command, exit status, timings, per-node outcomes, skip reasons and warnings. Fail the command on collection errors, missing or duplicate nodes, unexpected nodes or skips, incomplete reports, test or teardown failures, worker crashes or interruption. Preserve diagnostics and the original failure even if other workers pass.

## Runtime Files and Repository Guardrails

- Keep all default runner output under the repository's [gitignored](../.gitignore) `.local_runtime/`. This includes timing estimates, per-run and per-worker temporary directories, logs, reports and pytest caches for collection and execution. Isolate caches or disable them. Never track runtime files. Copy only deliberate acceptance snapshots to `artifacts/acceptance/11d/` after checking the worktree.
- A clean checkout must stay clean after `make test-parallel`. In a working tree with pending edits, preserve the exact pre-run Git status and existing edits. Never reset, clean or stash user work to satisfy this check.
- Each new or modified handwritten script or test file must be ≤ 350 lines. Require `make arch-check` to pass Ruff and strict mypy for the changed Python files. The current mypy target covers `scripts/*.py` but omits `backend/tests/`. Include any uncovered runner scripts and tests in the gate with a scoped strict check. Keep unrelated legacy tests outside that expansion.
- Prove zero diff against the recorded pre-implementation commit for `backend/src/`, `contracts/`, `backend/alembic/`, `web/` and all lockfiles, including `backend/uv.lock` and `web/pnpm-lock.yaml`. Check tracked changes and untracked additions.

## Explicitly Out of Scope

- No new dependencies, lockfile changes, business-code or schema changes, frontend work, CI infrastructure changes or Ticket 12 implementation.
- No reduced seed history, weakened assertions, substituted services, warning suppression, cached test outcomes or retries that hide failures. Preserve the serial gate in `AGENTS.md`.

## Acceptance Criteria & Verification Scenarios

- [x] **Tests first.** Demonstrate failing then passing tests for deterministic scheduling, unknown/stale weights, new files, parameterized IDs with special characters, invalid worker counts and exact reconciliation. Include a duplicate paired with an omission so a matching total alone cannot pass.
- [x] **Failure and isolation.** Exercise a failing worker, a truncated report and a controlled interrupt while a peer owns live resources. Verify nonzero exit, useful diagnostics, no orphan processes or test resources after graceful teardown, and an unaffected peer. All 13 existing runtime checks and full-history seed assertions remain green.
- [x] **Worktree and scope.** Capture `git status --porcelain=v1 --untracked-files=all` before and after each default run, before archiving evidence. Require empty output on a clean checkout and no change with pre-existing edits. Verify runtime paths are ignored and untracked. Include file line counts, lint/type-check scope and protected-path checks.
- [x] **Serial parity.** Run `make arch-check` and a full serial `make test` with per-node reporting. Preserve all 1,087 baseline IDs and list new self-tests separately. Every parallel run must match the current serial inventory and outcomes exactly, including the sole default skip and reason, with zero warnings. Verify targeted `make test PYTEST_ARGS='tests/runtime'` still works.
- [x] **Six-minute budget.** With dependencies installed and local services healthy, run `/usr/bin/time -p make test-parallel` twice consecutively with default settings, first without local timing history and then with the first run's measurements. **Both** outer `real` values must be ≤ 360 s, including collection, scheduling, worker setup, all tests, cleanup and aggregation. Report both values, machine resources and the slowest groups. Record any miss as an open performance item. Do not infer shared CI performance from local measurements.

## Mandatory Codex Deliverables

1. Archive the report, changed-file list, exact commands, red/green tests, architecture and serial logs, both parallel runs, per-worker timings, per-node parity and failure/cleanup evidence under `artifacts/acceptance/11d/`. Include `worktree.log`, `source-lines.log`, `protected-zero-diff.log` and the procedure to reproduce the run without local timing history.
2. Once verified, update this ticket and [STATUS.md](./STATUS.md) to `in_review` with exact counts, timings and evidence paths. Stop for three-way acceptance. Do not mark `done` or start Ticket 11e.

## 2026-12-13 自验与三方验收交接

2026-12-13 本地自验通过，等待三方验收。基线 `main@061b5e5`。新增全量并行入口、按耗时分配和按原序执行、逐节点核对、进程隔离与 25 项自检。`make arch-check` 通过（7/7 契约、7/7 架构测试、Ruff、严格 mypy 187 文件、ESLint）。`make test PYTEST_ARGS='-svv tests/parallel_runner'` 25 passed，`make test PYTEST_ARGS='tests/runtime'` 13 passed。`/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'` 外层 1357.38 s，pytest 1355.02 s。连续两次 `/usr/bin/time -p make test-parallel` 默认 6 进程，无历史 **308.73 s**、使用历史 **297.07 s**。三次全量均 **1111 passed, 1 skipped, 0 warnings**，1087 个原有节点与 25 个新增节点逐项一致。[验收报告](../artifacts/acceptance/11d/README.md) · [逐项对照](../artifacts/acceptance/11d/node-parity.tsv) · [改动清单](../artifacts/acceptance/11d/files.txt) · [原始证据](../artifacts/acceptance/11d/evidence.zip)

另在干净克隆中与串行任务并发验证，基线全量 380.18 s，Git 状态前后均为空。记录[并行争用下的超时](../artifacts/acceptance/11d/clean.log)作为性能观察项。首次在当前工作区按耗时重排用例时暴露了共享会话库的顺序依赖。保留[原始失败](../artifacts/acceptance/11d/order-failure.log)后修正为各进程沿用串行顺序，再从零历史完成上述两次实跑。签收仍需串行 `make test`。未提交 Git，未启动 11e。

## 2026-12-13 第一次返工与复验交接

2026-12-13 第一次返工自测通过，等待三方复验。基线 `main@061b5e5`。修复嵌套中断时子进程失管和串行自检继承选项的问题，保留正式入口保护。新增 5 项回归。审核原始探针 4 个中断时点及延长等待对照通过。`make arch-check` 7/7 契约、7/7 架构测试、Ruff、严格 mypy 188 文件、ESLint 通过。`make test PYTEST_ARGS='-svv tests/parallel_runner'` 30 passed，`make test PYTEST_ARGS='tests/runtime'` 13 passed。`/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'` 外层 1125.37 s，pytest 1123.04 s。连续两次 `/usr/bin/time -p make test-parallel` 默认 6 进程，无历史 **291.40 s**、使用历史 **287.84 s**。三次均 **1116 passed, 1 skipped, 0 warnings**，1087 个基线节点与 30 个 11d 自检逐项一致。[本轮报告](../artifacts/acceptance/11d/rework-1/README.md) · [逐项复算](../artifacts/acceptance/11d/rework-1/node-parity.tsv) · [本轮改动](../artifacts/acceptance/11d/rework-1/files.txt) · [实跑证据](../artifacts/acceptance/11d/rework-1/evidence.zip)

自检辅助函数先向内层调度器发 SIGINT，等待回收工作进程后再抛出原始异常。四种串行环境（默认、`PYTHONWARNINGS=default`、`PYTEST_PLUGINS=doctest`、两者同时设置）各通过全部 30 项自检，原运行器未改动。[审核探针与环境复核](../artifacts/acceptance/11d/rework-1/probe-audit.log)。保持 `in_review`，未提交 Git，未启动 11e。

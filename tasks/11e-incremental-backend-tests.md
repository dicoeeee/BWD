# 11e: Incremental Backend Tests by Change Impact (`chore/test`, Stage 1)

- **Milestone**: M4 · Engineering efficiency, scheduled after `11d` and before [11f Fast Development Feedback Loop](./11f-fast-development-feedback-loop.md)
- **Blocked by**: [11d Parallel Backend Tests](./11d-parallel-backend-tests.md)
- **Status**: `done`
- **Context to Read**: [AGENTS.md](../AGENTS.md), [Makefile](../Makefile), [architecture](../docs/architecture.md), [existing grimp checks](../backend/tests/arch/test_layer_boundaries.py), [shared fixtures](../backend/tests/conftest.py), [11c regression evidence](../artifacts/acceptance/11c/rework-1/README.md) and the signed-off 11d runner.

## Goal

Add `make test-affected` for development and rework. Select tests for changed behavior and its direct and transitive consumers, explain every selection, and reuse the 11d parallel runner. Target **≤ 90 seconds** for a localized change on the 11d reference machine. Keep `make test` and `make test-parallel` as full-suite commands with the existing sign-off requirements.

## What to Build

1. **Identify the change set.** Default to local changes against `HEAD`. Support `make test-affected BASE_REF=<ref>` to include committed branch changes since the merge base. Record the resolved baseline and include staged, unstaged and new non-ignored files. Handle spaces, additions, deletions and both sides of renames. Read the baseline without changing the checkout or index.
2. **Trace consumers.** Map changed Python paths to their owning modules. Walk grimp reverse imports transitively with cycle protection. Use Git's changed line ranges and the Python AST on both sides of the diff to account for removed and new dependencies. Start with module scope and narrow only where the static rules below permit it.
3. **Resolve tests.** Collect the current pytest node IDs with 11d discovery. Union affected module tests, consumer tests, changed tests and explicit business rules. Include every collected case in new or modified test files, including untracked files and all parameter variants. Follow shared helpers and fixture consumers, including applicable `conftest.py` scopes. Deduplicate exact IDs and retain every reason. Never use historical duration to exclude a test.
4. **Cover indirect calls.** Maintain a small reviewed mapping from business entry points to test files or test functions for HTTP, dependency injection, worker tasks and subprocesses. Include relevant contract and `ANTI-01`–`ANTI-03` integration tests even when the test imports no domain code.
5. **Run and explain.** Reuse 11d scheduling, worker isolation, failure propagation, cleanup and result reconciliation against the selected inventory. Print a concise summary and save a machine-readable report with status, baseline, changed paths/symbols, dependency chains or rule IDs, selected and unselected counts, selected node IDs, reasons, fallback cause, outcomes and wall time. Label subset results clearly. Keep them out of full-run evidence and timing history.

## Limits of Static Selection

- **Symbol scope.** Narrow only for unambiguous top-level functions or classes, explicit `from … import …` bindings and direct attribute references with a statically known owner. Treat a method edit as a change to its class. Follow an alias or facade re-export only when the binding is explicit and unique.
- **Module scope.** If the change or a binding needed to trace it involves other module-level statements, decorators, metaclasses, wildcard imports (`import *`), reflection, dynamic dispatch or any ambiguity, include the entire affected module and all direct and transitive consumers. Never prune that branch by symbol. If parsing fails or the consumer set cannot be bounded, run the full 11d suite.
- **Entry-point coverage.** Detect HTTP routes and worker tasks independently of the mapping, including new and renamed files. Check changed or impacted entry points on both revisions. A missing file registration or an unmapped route/task in an otherwise registered file forces the full 11d suite. Validate every mapping target against current pytest collection before running a subset. Any missing or empty target forces the full suite, even if other rules matched. Report `UNMAPPED_ENTRYPOINT` with path and entry point, or `INVALID_MAPPING_TARGET` with rule and target, in both console and report.

## Selection and Fallback Rules

| Change or condition | Required behavior |
| --- | --- |
| Local change with resolved consumers | Run the affected tests and applicable business rules. New symbols without known callers include the owning module's tests. |
| Shared fixture or helper | Select all known consumers. Use the full suite if the scope cannot be bounded. |
| Shared DB models, schema or migrations, global settings, root test infrastructure, runner or selection rules | Run the full 11d suite and report why. |
| Unmapped entry point, invalid target, unknown impact, unresolved deletion, failed analysis or empty selection for a relevant change | Run the full 11d suite with the reason. If discovery or execution cannot complete, exit nonzero with diagnostics. |
| Resolved change set is empty or contains only explicitly recognized documentation | Exit **0** with **`NO_APPLICABLE_CHANGES`** in the console and report. Set `reason=clean` for an empty diff and `reason=docs_only` for a nonempty documentation-only diff. List excluded paths and record `selected=0`, `executed=0`. Start no test workers and emit no test pass verdict. |

Decide the no-change case only after resolving the entire diff, including `BASE_REF` and untracked files. A clean working tree may still contain branch changes. Restrict documentation exclusions to known documentation paths. Markdown used as test input is relevant. For mixed changes, combine selections and let any full-suite trigger take precedence. Never drop expensive cases to meet the time target.

## Runtime Files and Repository Guardrails

- Write default `make test-affected` reports, logs, temporary files and caches under the repository's gitignored `.local_runtime/` for every outcome, including no-change and full fallback. Preserve existing edits and Git status. Only explicitly selected acceptance snapshots belong under `artifacts/acceptance/11e/`.
- Keep each added or modified handwritten file ≤ 350 lines. Apply the [11d](./11d-parallel-backend-tests.md) Ruff and strict mypy checks to changed Python scripts and tests.
- Prove zero diff against the recorded pre-implementation commit for `backend/src/`, `contracts/`, `backend/alembic/`, `web/` and all lockfiles, including `backend/uv.lock` and `web/pnpm-lock.yaml`. Include untracked additions in the check. Use isolated fixtures for simulated changes.

## Acceptance Criteria & Verification Scenarios

- [x] **Tests first.** Cover staged, unstaged, committed and untracked changes, renamed and deleted symbols, aliases, transitive imports, cycles, fixtures, parameterized IDs, mixed changes, missing rules and empty selections. Demonstrate that an unrelated module stays out of a bounded selection and a relevant unmapped change cannot silently pass.
- [x] **No-change contract.** Test clean and docs-only cases separately. Assert exit 0, `NO_APPLICABLE_CHANGES`, the exact reason, zero selected/executed, no worker launch and no pass verdict. Verify a committed code change against `BASE_REF`, an untracked test and a Markdown fixture each bypass this path.
- [x] **Conservative selection.** Compare a direct static reference with each ambiguous construct above. Assert module-wide consumer coverage or full fallback. Test a new unregistered route file, a new task in a registered worker file, and a stale test target alongside a valid rule. Assert actual full-suite selection and the corresponding reason and offending path or target.
- [x] **Worktree and scope.** Check default report locations and unchanged `git status --porcelain=v1 --untracked-files=all` before archiving evidence. Verify line counts and zero protected-path changes.
- [x] **Graph title regression.** In an isolated fixture, change only [`pattern_titles`](../backend/src/bwd/domains/workbench/facade.py). Trace [`kb_tools.py`](../backend/src/bwd/apps/api/kb_tools.py) to `POST /api/v1/kb/tools/graph`. The selection must include all cases in [11c graph](../backend/tests/ticket11c/test_graph.py), [Workbench replay](../backend/tests/workbench/test_anti_03_replay.py), [ANTI-03](../backend/tests/integration/test_anti_03.py), [seeded smoke](../backend/tests/kb/test_seeded_tool_smoke.py) and both variants of `test_active_switch_removes_from_all_tools_and_inline` in [KB lifecycle](../backend/tests/kb/test_lifecycle_search.py). These nine existing cases are a minimum. Discover new cases dynamically.
- [x] **Reverse dependency regression.** A change to [`check_output_spec`](../backend/src/bwd/domains/evaluation/_internal/output_spec_validator.py) must reach the Evaluation facade, Workbench [S8 checks](../backend/src/bwd/domains/workbench/_internal/s8_checks.py), [merged-package tests](../backend/tests/workbench/test_s8_merged_checks.py) and [ANTI-01](../backend/tests/integration/test_anti_01.py). Verify the reported chain.
- [x] **Compare with full runs.** Replay a controlled regression in isolation. Compare affected and full results on the same revision and show that every failing node in the full run was selected and failed in the subset. Restore the passing case and verify matching selected outcomes, skip reasons and zero missing or duplicate executions. Exercise full fallback and worker failure explicitly.
- [x] **Measure developer feedback.** Time `/usr/bin/time -p make test-affected` for the localized graph-title scenario, including discovery, analysis, execution, cleanup and reporting. Record selected/total counts, elapsed time against the 90 s target and any bottlenecks. Report full fallbacks separately. Verify `make arch-check`, full serial `make test` and full `make test-parallel`, preserving 11d parity and timing checks.

## Explicitly Out of Scope

Runtime coverage indexing (`coverage.py`, Stage 2), new dependencies, cached pass results, a second scheduler, product or schema changes, frontend selection and changes to CI or formal acceptance policy. Ticket 12 owns the future `ANTI-04` release integration test.

## Mandatory Codex Deliverables

1. Document the command, baseline semantics, rule maintenance and fallback behavior. Archive acceptance snapshots under `artifacts/acceptance/11e/` covering the changed-file list, exact commands, red/green logs, selection and fallback reports, full-run comparisons, timings and cleanup. Include `worktree.log`, `source-lines.log` and `protected-zero-diff.log`.
2. Once verified, update this ticket and [STATUS.md](./STATUS.md) to `in_review` with results and evidence paths. Stop for three-way acceptance. Do not mark `done` or start Ticket 12.

## 2026-12-13 本地自测与三方验收交接

2026-12-13 · 基线 `main@e6fb262`。新增 `make test-affected`、Git 双版本 AST 与 grimp 反向依赖追踪、入口映射和独立报告。共用 11d 调度、进程隔离和逐例核验。

`make test PYTEST_ARGS='-svv tests/affected'` **55 passed**。隔离的 11d 基线仅改动 `pattern_titles`，`/usr/bin/time -p make test-affected` 选中 **33/1117**，覆盖要求的 9 项，注入回归时与全量同样失败 5 项，恢复后 33 项逐例一致，**23.95 s**。`check_output_spec` 追到 Evaluation、S8、合并检查和 ANTI-01，因根夹具回退 1117 项，366.02 s。当前工作区运行 `make test-affected` 因运行器改动回退全部 1172 项，338.72 s。

`make arch-check` 通过（7/7 导入契约、7/7 架构测试、Ruff、严格 mypy 198 文件、ESLint）。`/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'` 外层 **1870.79 s**。连续两次 `/usr/bin/time -p make test-parallel` 默认 6 进程，无历史 **301.69 s**、有历史 **291.21 s**。三次均 **1171 passed, 1 skipped, 0 warnings**，保留全部 1117 个原节点及原跳过原因。受保护路径及锁文件零差异。

[验收报告](../artifacts/acceptance/11e/README.md) · [逐例对照](../artifacts/acceptance/11e/node-parity.tsv) · [改动清单](../artifacts/acceptance/11e/files.txt) · [原始快照](../artifacts/acceptance/11e/evidence.zip)。保持 `in_review` 等待三方验收，未提交 Git，未启动 12。

## 2026-12-14 第 1 轮返工与三方复验交接

基线 `main@e6fb262`，保持 `in_review`。先新增 18 项失败回归，再修复组合 HTTP 路径、赋值别名及未判定注册、反射中转、`pytest_plugins` 夹具作用域。后补边界用例后，本轮共新增 29 项。主要改动在 [affected](../backend/tests/affected/) 的 `selection.py`、`http_clients.py`、`entries.py`、`graph.py`、`plugins.py`、`test_rework.py` 和[操作说明](../docs/test-affected.md)。

`make test PYTEST_ARGS="-svv --tb=short -p no:cacheprovider --basetemp=$d/targeted-tmp tests/affected tests/parallel_runner"` **114 passed**（84 + 30）。`make arch-check` 通过 7 条导入契约、7 项架构测试、Ruff、严格 mypy 201 文件和 ESLint。本节命令中的 `d=$PWD/.local_runtime/11e-r1`，详见[完整命令](../artifacts/acceptance/11e/rework-1/commands.log)。

隔离副本含 5 个评审用例。`/usr/bin/time -p make test-affected` 的图谱对照选中 **172/1206** 项，保留要求的 9 项和参数变体，错误标题仅令新增 HTTP 用例失败（59.80 s），恢复后全部通过（**54.94 s**）。反射注入选 2 项并暴露间接失败。小仓库实跑验证未映射入口 2/2、根插件 3/3 强制回退及失败传播，评审原样例另核对全选计划 1207/1207、1206/1206。

`/usr/bin/time -p make test PYTEST_ARGS="-vv -rs --durations=0 --durations-min=0 -p no:cacheprovider --basetemp=$d/serial-tmp"` 外层 **1369.06 s**。首次并行冷跑 488.73 s 超时，热跑 298.10 s，均逐例一致。保留该组记录后在负载回落时复测，连续两次 `/usr/bin/time -p make test-parallel` 默认 6 进程，无历史 **302.84 s**、有历史 **286.99 s**。串行和两组并行均 **1200 passed, 1 skipped, 0 warnings**，仅可选 live iCode 跳过，逐例零漏跑、重复或额外执行。每次实跑前后 Git 状态和内容摘要一致，受保护路径和锁文件零差异。

[返工报告](../artifacts/acceptance/11e/rework-1/README.md) · [节点对照](../artifacts/acceptance/11e/rework-1/node-parity.tsv) · [原始证据](../artifacts/acceptance/11e/rework-1/evidence.zip)。等待三方复验，未提交 Git，未启动工单 12。

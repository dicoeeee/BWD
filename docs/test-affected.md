# Backend change-impact tests

Run from the repository root with the locked backend environment and healthy local PostgreSQL, Redis and MinIO. Follow [AGENTS.md §5.1](../AGENTS.md) for development and sign-off.

```sh
unset PYTEST_ARGS PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONWARNINGS
make test-affected
make test-affected BASE_REF=origin/main
make test-affected TEST_WORKERS=2
```

The default compares the index and working tree with HEAD and includes non-ignored untracked files. Renames contribute both names. BASE_REF uses a locally available ref and its merge base with HEAD to include committed branch work. There is no fetch, checkout or index update. Six workers are available by default.

A green subset covers the listed nodes only. Run `make test PYTEST_ARGS='tests/kb'` for a specific test directory. For final acceptance run `make arch-check` and one `make test-parallel` on the final code. A verified successful full fallback can replace that full run only under §5.1. Compare serial and parallel runs when changing the parallel runner, shared fixtures or isolation.

## How the 90 second plan works

The [selector](../backend/tests/affected/selection.py) merges matches by complete pytest node ID. The strongest priority wins and all matching reasons remain in the report.

| Priority | Included tests |
| --- | --- |
| P0, mandatory | All collected variants in changed, added, renamed or untracked test files and all collectible unresolved failures on the current key |
| P1, mandatory | Same-name module tests, reviewed module owners and critical contracts in [rules.py](../backend/tests/affected/rules.py), domain contracts, ANTI-01 through ANTI-03 for BWD source changes, graph consumers and S8 checks for their owners |
| P2, optional | Direct imports, nested fixture scopes and identified consumers of affected root fixtures |
| P3, optional | Other transitive consumers, business integration, endpoint, task, DI and subprocess mappings |

The [planner](../backend/tests/affected/budget.py) uses the [11d scheduler](../backend/tests/parallel_runner/schedule.py) and its actual worker limit and file groups. It reads `.local_runtime/parallel/times.json` from a successful full run. Missing or unusable history gives `history=missing` or `invalid`. Unmeasured nodes and invalid entries use 11d seed estimates, file estimates or 0.15 seconds per node. See `default_estimates` for the count among selected tests.

The estimate reserves 12 seconds for discovery, analysis and startup, then allows twice the largest predicted worker load for cold fixtures and contention. The planner tries P2 before P3, cheapest first within a tier with node ID as the tie-breaker. It recomputes placement before accepting each addition. Mandatory work can exceed 90 seconds. Inspect `mandatory_seconds` and `over_budget` in that case. There is no time-based cancellation. Workers run assigned nodes in collection order and verify discovery, phases, skips and cleanup. Even a full fallback leaves the full timing history unchanged.

## Local failures

`.local_runtime/affected/last-failed.json` belongs to this checkout. A branch uses its full `refs/heads/<branch>` name across commits. A detached HEAD uses `detached:<full SHA>` even when the same commit is a branch tip. BASE_REF has no effect on the key. Separate copies use separate files.

Only actual failures from this command are added. A successful retest clears that node. A skipped case, interrupted run, collection failure, clean tree or docs-only run cannot clear pending failures. A disappeared ID remains pending and is listed under `missing_failed` until it can be verified again. There is no pass cache. A malformed failure file is reported as an error to preserve its contents.

### Identity and crash recovery

The [target resolver](../backend/tests/affected/targets.py) compares the NFC form of the complete changed path followed by the pytest delimiter. If this finds no nodes, Git may have kept the old spelling after a case-only rename. The resolver checks each directory entry by device and inode and retries with the on-disk spelling. It never folds case. Filenames and parameter labels can contain `::`. Assignment, reports and failure state keep the original pytest ID.

Directly mapped contracts are selected before graph construction. A malformed Python file logs its path and revision, while analysis continues on the other files.

Each worker writes and syncs one phase at a time to `w*/phases.jsonl`. On an abnormal exit, observed failures in the readable prefix are retained even without a final worker report. A node can clear a pending failure only after ordered, passing setup, call and teardown with consistent journal, process and report evidence. An incomplete run preserves every unresolved ID. Check `evidence_errors` for recovery diagnostics.

## Reading results

The first runner line gives the path to `.local_runtime/affected/run-*/report.json`. The same directory holds the 11d collection and worker evidence. A typical console excerpt might look like this.

```text
WARNING ROOT_FIXTURES backend/tests/conftest.py
test-affected subset selected=17/1200 {'P0': 2, 'P1': 10, 'P2': 4, 'P3': 1} history=loaded estimate=38.00s budget=90s over=None retry=1
Subset only. Full acceptance still required: make test-parallel
```

| Result | How to interpret it |
| --- | --- |
| NO_APPLICABLE_CHANGES | Clean or docs only. Exit 0 with zero executions and no pass verdict. Only root README.md, AGENTS.md and Markdown under docs/, tasks/ and 01_phase1_design/ qualify. Fixture Markdown is effective input. |
| subset | Inspect baseline, changed_paths, changed_symbols, chains, priorities, selected_ids and reasons. A star means module scope. omitted separates unrelated nodes from candidates excluded for budget. worker_seconds gives planned loads. wall_seconds measures the runner. |
| WARNING | Each unknown input, indirect root fixture, unmapped entry point, invalid target, unresolved deletion, empty impact or uncertain analysis is reported. Keep mandatory tests and identifiable consumers and add bootstrap, auth, health and ANTI smoke tests. No runnable candidates means failure. |
| FULL_FALLBACK | Check every fallback reason. Triggered by an unresolved Git baseline or a direct change to the GLOBAL list in selection.py. It covers shared models, settings, DB wiring, contracts, migrations, root test infrastructure, runners, Makefile and backend build/test configuration. A mixed diff retains all direct triggers. |
| FAILED | Inspect error, outcomes, skip_reasons and each worker's pytest.log, process.json and report.json for partial results. A crash, warning from pytest, incomplete cleanup or missing, extra or duplicate execution fails verification. Static selection warnings are separate. |

## Invalid targets

The selector checks every RULES target at discovery, every OWNERS target for a changed module and every CONTRACTS target for a changed domain. Each missing target produces its own console and report warning, even if another target matches or a global change forces full execution.

```text
WARNING INVALID_MAPPING_TARGET CONTRACTS collector -> tests/contracts/test_storage.py
```

Check renamed files and function IDs in [rules.py](../backend/tests/affected/rules.py). Valid targets keep their reasons and priorities. The selector retains mandatory nodes and adds core smoke tests. A stale mapping alone never forces a full run. Effective changes with no runnable candidates fail.

## Maintaining coverage

1. [Git and AST analysis](../backend/tests/affected/changes.py) compares baseline blobs with current files. [Import analysis](../backend/tests/affected/graph.py) builds both grimp graphs. Unique static bindings allow symbol narrowing. A method belongs to its class. Dynamic calls, decorators, reflection, re-exports and ambiguous bindings can expand scope. [Plugin analysis](../backend/tests/affected/plugins.py) follows literal pytest_plugins registrations.
2. [HTTP client analysis](../backend/tests/affected/http_clients.py) follows the application factory, helpers, concatenation and f-strings. [Registration scanning](../backend/tests/affected/entries.py) follows import aliases and assignment chains. Static analysis can miss calls through an HTTP base_url containing a path, registration on a factory return value, in-module reflection or plugins registered across test files. A green subset may miss indirect regressions.
3. Update OWNERS, CONTRACTS and RULES for new or moved modules, endpoints, worker tasks, injected services and subprocesses. Use backend-relative test files or function IDs for dispatch targets. Function targets include all parameter variants. Preserve contract and ANTI coverage and review prefixes and routing edges. Add an affected and an unrelated consumer to the regression tests.

```sh
make test PYTEST_ARGS='-svv tests/affected tests/parallel_runner'
make arch-check
make test-parallel
```

See the [11f measurements](../artifacts/acceptance/11f/README.md) and the [historical 11e evidence](../artifacts/acceptance/11e/rework-1/README.md).

# Backend change-impact tests

Run from the repository root with the locked backend environment and healthy local PostgreSQL, Redis and MinIO. Use the same prerequisites as [the parallel suite](../tasks/11d-parallel-backend-tests.md). Unset `PYTEST_ARGS`, `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` and `PYTHONWARNINGS` first.

```sh
make test-affected
make test-affected BASE_REF=origin/main
make test-affected TEST_WORKERS=2
```

The first command examines staged, unstaged and non-ignored untracked paths against `HEAD`. The second resolves the merge base of `HEAD` and the locally available ref, so committed branch work is included even with a clean working tree. Git paths are NUL-delimited. Renames contribute both names. There is no fetch, checkout or index update. An invalid ref causes full fallback. The default worker limit is six.

Use this during development and rework. Keep serial `make test` for acceptance, `make test PYTEST_ARGS='tests/kb'` for explicit filters and `make test-parallel` for full parallel feedback. A green subset only describes the tests it executed.

## Reading the output

The first line from the runner gives the path to `.local_runtime/affected/run-*/report.json`. The same directory holds the 11d collection and worker evidence. Each worker rescans the full inventory and checks its exact assigned IDs and original order. The existing duration estimates affect scheduling only. This command never publishes parallel history, including on full fallback.

| Console or report | Meaning |
| --- | --- |
| `NO_APPLICABLE_CHANGES` | Exit 0 with `reason=clean` or `reason=docs_only`. Zero selected and executed. No collection, worker or pass verdict. See `excluded_paths`. |
| `subset` | The union of file, fixture, consumer and business-rule matches. Inspect `changed_symbols`, `chains` and per-node `reasons`. A star means module scope. |
| `FULL_FALLBACK` | All discovered tests are scheduled. See `fallback` for all causes. A real failure still exits nonzero. |
| `FAILED` | Inspect `error`, `outcomes`, `skip_reasons`, and the affected job's `pytest.log`, `process.json` and `report.json`. A crash can leave partial outcomes. |

Only root `README.md`, `AGENTS.md` and Markdown under `docs/`, `tasks/` and `01_phase1_design/` are excluded. Fixture Markdown, unknown files, shared models, settings, contracts, migrations and root test or runner changes require full testing. A mixed diff inherits every full-run trigger. Analysis errors, unresolved deletions and empty selections for relevant changes also trigger the full suite.

## Updating coverage

1. [Git and AST analysis](../backend/tests/affected/changes.py) reads the baseline blobs and current files. [Import analysis](../backend/tests/affected/graph.py) builds a grimp graph for each revision, including unpackaged test helpers and scripts. A method belongs to its class. Unique explicit imports and known module attributes allow narrowing. Unclear bindings, decorators, metaclasses, dynamic dispatch or module statements widen the affected branch. At each re-export, reflection or dynamic dispatch that can access an imported name widens the whole branch even if there is no direct name reference. An unbounded dynamic import forces a full run.
2. [Resolution](../backend/tests/affected/selection.py) walks reverse imports with cycle protection. It includes all collected cases of edited tests, every parameter variant, and the directory subtree of an impacted `conftest.py`. [Plugin analysis](../backend/tests/affected/plugins.py) links literal `pytest_plugins` strings, lists and tuples to their registering scope. Reaching root fixtures triggers `ROOT_FIXTURES`. Dynamic or unresolved registrations require a full run. Discovery errors still exit nonzero.
3. [HTTP client analysis](../backend/tests/affected/http_clients.py) checks requests through the app factory and shared test helpers. It follows unique string bindings, concatenation and f-strings. Unknown paths and opaque client uses stay in scope. A route string in a rule table alone is insufficient evidence of a request. Keep the explicit graph and ANTI cases in the mapping.
4. When adding or moving an endpoint, task, injected service or subprocess, update [rules.py](../backend/tests/affected/rules.py). Keys pair the repository path with a method and path, task name, or named DI or subprocess rule. Use complete backend-relative filenames or `tests/path.py::test_function` as targets. Function targets include parameter variants. Keep contracts and the relevant ANTI integrations in each group. Update mounting prefixes and reviewed routing edges when changing router composition.
5. [Registration scanning](../backend/tests/affected/entries.py) is independent of the targets. It follows import aliases and assignment chains such as `register = router.post` and `register = app.task`. Extend it for new registration syntax. Any ambiguous registration or missing impacted route or task on either side reports `UNMAPPED_ENTRYPOINT`. An empty or stale target anywhere reports `INVALID_MAPPING_TARGET`. Both include the offending key and trigger full fallback. Add fixture tests covering the previously missed entry and an unrelated consumer, then run the following checks.

```sh
make test PYTEST_ARGS='-svv tests/affected'
make arch-check
make test
make test-parallel
```

This is static analysis. Keep dispatch rules under review for calls that Python imports cannot express. See the [11e verification record](../artifacts/acceptance/11e/README.md) for the initial comparison and [rework 1](../artifacts/acceptance/11e/rework-1/README.md) for the reviewer probes and updated timings.

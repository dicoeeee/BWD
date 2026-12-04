# 03: External Ports, Fault-Injectable Mocks, `icode` Bridge & Contract Tests (M0)

- **Milestone**: M0 · Foundation
- **Blocked by**: `02: Kernel Enums, Canonical DB Schema Migration & Demo Fixtures`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `docs/architecture.md`, `contracts/ports.md`

## What to Build
Implement the entire Layer 2 (`backend/src/bwd/ports/` + `backend/src/bwd/adapters/`) and complete composition root `backend/src/bwd/apps/bootstrap.py`, proving every external system can be swapped solely via adapter configuration. **(Recommended sequential sub-steps for clean 1–2 session delivery: Sub-step A = Ports + Core Data/Release Mocks; Sub-step B = Eval/Agent/`icode` + Infrastructure + Contract Test Suite)**:
1. **Sub-step A · Ports & Core System Mocks**:
   - Pure `typing.Protocol` definitions + DTOs in `backend/src/bwd/ports/` matching `contracts/ports.md` verbatim (`BaPlatformPort` with keyset cursor + `fetch_artifact_bytes`, `CodeHostMrPort` with `(repo_id, mr_iid)` + per-repo `repo_ranges[]` + `RepoFileRef`, `PlatformAPort` with **all 7 fault modes incl. `timeout_and_old_not_in_flight`, `timeout_and_in_flight_old`, & `timeout_and_digest_mismatch`**, `CorpWikiPort`, `KbGitPort` with optimistic lock `expected_blob_sha` / immutable tag / promotion PR / commit diff, `ObjectStoragePort`, `AuthIdentityPort`); all bundle digest mocks reuse `kernel.digests.compute_tree_digest`;
   - Complete `adapters/mock/` implementations + `adapters/enterprise/` typed stubs.
2. **Sub-step B · `legacy_eval` EvalService Mock, `icode` Bridge, DI & Contract Tests**:
   - `EvalServicePort` + `adapters/mock/eval_service_mock.py` writing strictly into PostgreSQL **`legacy_eval` schema** (supporting sample CRUD/repro/heatmap/freeze, `get_dataset_release`, API 3 dedup/capacity, API 1 legacy `{eval_id}` auto-idempotency + batch idempotency, and API 2 `duration_sec`/`token_usage`/compact `HostVerificationReceipt` with `receipt_digest` + `ANTI-01` fault hooks);
   - `SkillEvalHarnessPort` (`mini_fixture` + `real_repo` switch);
   - `AgentRuntimePort`: deterministic `adapters/mock/agent_stub.py` + `adapters/local_agent/icode_adapter.py` invoking `icode run --agent <BWD_ICODE_AGENT> --workdir <worktree> --json` (worker-local worktree, strict JSON & `allowed_paths` validation, subprocess group kill on timeout); test timeout/bad-JSON/out-of-bounds edits in CI using a controllable fake subprocess (plus optional skipped-in-CI real `icode` zero-business-data smoke test when `BWD_RUN_LIVE_ICODE_SMOKE=1`);
   - Wire all ports into `backend/src/bwd/apps/bootstrap.py` following the exact global `BWD_ADAPTER_MODE=mock|enterprise` resolution table in `docs/architecture.md §4` + per-port overrides, and complete the shared **Port Contract Test Suite** (`backend/tests/contracts/`).

## Explicitly Out of Scope
- Do NOT add an `EmbeddingRerankPort` (owned internally by `domains/kb/_internal/`).
- Do NOT add any MR scheduler adapter (zero coupling to MR shell script).

## Acceptance Criteria & Verification Scenarios
- [ ] Every Port has passing contract tests under `backend/tests/contracts/` validating normal paths AND all fault-injection hooks (incl. BA 201 same-timestamp pagination, CodeHost 2-repo commit ranges without target-branch pollution, all 7 Platform A fault modes incl. `timeout_and_old_not_in_flight`, `KbGitPort` optimistic lock conflict, `EvalServiceMock` writing exclusively to `legacy_eval` schema with legacy `{eval_id}` + `duration_sec`/`token_usage`/`receipt_digest`, `icode_adapter` fake-subprocess timeout kill & `allowed_paths` enforcement).
- [ ] `bootstrap.py` resolves all per-adapter defaults deterministically for both `BWD_ADAPTER_MODE=mock` and `enterprise` and supports per-port overrides.
- [ ] `make arch-check` verifies all 6 architecture boundaries pass.

## Mandatory Codex Deliverables
1. `pytest backend/tests/contracts` pass report listing every Port contract verified.
2. `make arch-check` pass output.
3. Update `tasks/STATUS.md` marking `03` as `done`.

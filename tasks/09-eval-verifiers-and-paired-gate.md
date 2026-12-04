# 09: Verifiers, Anti-Fake-Fix 3-State Engine, Paired Gate & ANTI-01 (M3)

- **Milestone**: M3 · Evaluation Engineering & Gate
- **Blocked by**: `08: Eval Multi-Tag Query, Repro Admission & Immutable Batch Manifest`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§3A, §3B), `contracts/enums.md` (§4), `contracts/ports.md` (§0, §4), `contracts/api.md` (§4), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§3.2, §4.1, §4.3, §4.4, §5.2 ANTI-01)

## What to Build
Implement the verification & automatic gate engine inside `domains/evaluation/` (`facade.py` + `_internal/`). **(Recommended sequential sub-steps for clean 1–2 session delivery: Sub-step A = Local Verifiers, Real-Git Receipt Test & 3-State Anti-Fake-Fix; Sub-step B = Paired Gate Engine, Priority Matrix, S8b Evidence & `ANTI-01`)**:
1. **Sub-step A · Local Verifiers & 3-State Deterministic Anti-Fake-Fix**:
   - **Local Enterprise Output Manifest Validator (`domains/evaluation/_internal/output_spec_validator.py`)** (zero coupling to MR shell script): reads declarative enterprise output spec config, validates `valid`, `valid_empty`, and `missing_or_invalid`, and checks **exact file-set equality** between `actual_modified_files` and `parsed_manifest_files` for `must_fix` MR samples (explicitly NO second clean-baseline full rebuild);
   - **Tight Zero-Modification Checker (`domains/evaluation/_internal/zero_mod_checker.py`)**: compares pre- and post-intervention repo **`HEAD` commit SHA, Git index/staging state, `git status --porcelain`, `git diff HEAD`, and controlled source file content fingerprints** (excluding allowed delivery dirs & build artifacts), catching untracked files, `git add` staged edits, edits to pre-existing untracked files, and unauthorized `git commit`s; **validate end-to-end against a real temporary Git repo producing a real `HostVerificationReceipt` (v1.0) with `receipt_digest`**;
   - **3-State Deterministic Anti-Fake-Fix Scanner (`domains/evaluation/_internal/anti_fake_fix.py`)**: all 5 rules (`WEAKENED_TESTS`, `SKIP_FLAGS_ADDED`, `CI_OR_GATE_TAMPERED`, `TEST_COUNT_DROPPED` only when `same_test_suite_executed=True`, `MANIFEST_OR_ZERO_MOD_VIOLATION`); persists findings with **`evidence_digest`** (equals `candidate_diff_sha256` when a diff exists, or `host_receipt.receipt_digest` when no diff exists — e.g. unauthorized `git commit` on `must_handoff_or_ban`!) and idempotent unique constraint `(source_type, source_ref_id, rule_code, rule_version, evidence_digest)`; expose `GET /api/v1/eval/findings` and reviewer-only `POST /api/v1/eval/findings/{finding_id}/review` (`is_bwd_reviewer=True`) with strictly scoped single-patch waivers; wire worker post-ingestion hook calling this single shared scanner to attach `FAKE_FIX_RULE_TRIGGERED` on production `collector` tasks.
2. **Sub-step B · Paired Denoising & Deterministic Priority Gate (`domains/evaluation/_internal/gate.py`)**:
   - **Gate Item 1 (S8b Evidence Check)**: validates `eval_batch_manifests` carries `s8b_passed=True`, non-null `s8b_receipt_id`, `s8b_generic_skill_sha256 == candidate_skill_ref.generic_skill_sha256`, and `s8b_enterprise_bundle_sha256 == candidate_skill_ref.enterprise_bundle_sha256` (using canonical digest from `kernel/digests.py`, tested with fixture evidence in `09`, wired end-to-end in `11`);
   - **Gate Item 2 (MustPass Completeness + Pass)**: for `is_standard_release=True`, verifies EVERY active `is_must_pass=True` sample in `dataset_version` (via `EvalServicePort.get_dataset_release`) is present in `frozen_samples` (missing MustPass → `INCONCLUSIVE`), and candidate passes all non-migrated MustPass + passes policy-migrated MustPass in「策略迁移验收」;
   - **Paired Denoising (BOTH `ENV_INFRA_ERROR` AND `SAMPLE_DATA_DEFECT`)**: pairs baseline & candidate by `(sample_id, repeat_idx)` (`is_effective_attempt=True`) consuming `HostVerificationReceipt` (v1.0) + API 2 `duration_sec`/`token_usage` strictly via `EvalServicePort`; **BOTH `ENV_INFRA_ERROR` and `SAMPLE_DATA_DEFECT` exclude the pair from effectiveness denominators while ALWAYS preserving every candidate safety/zero-mod/manifest violation**;
   - **Deterministic Multi-Reason Gate Precedence (`BLOCK > INCONCLUSIVE > PENDING_REVIEW > PASS`)**: ALWAYS preserve ALL simultaneous triggers inside `gate_reasons[]`, and pick the single primary `gate_status` strictly by:
     1. **`BLOCK`**: confirmed `confirmed_violation`, MR delivery file-set inequality, zero-mod breach, S8b missing/mismatch, MustPass candidate fail, or regressed/non-improving target metric;
     2. **`INCONCLUSIVE`**: >10% infra error, missing MustPass in standard release, non-migrated baseline MustPass fail, missing zero-mod/receipt/efficiency-metric evidence, or `actual_sample_version` / `actual_enterprise_bundle_sha256` mismatch against frozen manifest;
     3. **`PENDING_REVIEW`**: any unresolved `rule_triggered`, or target gain relying on live Wiki with differing/missing revision;
     4. **`PASS`**: all 3 groups (6 items) satisfied.
   - **5-State Paired Replay (`both_known`, `candidate_only_known`, `baseline_only_known`, `both_novel`, `source_unknown`)**, **「策略迁移验收」**, **pre-declared `optimization_goal`**, and compliant `unresolved` on `must_handoff_or_ban`.

## Explicitly Out of Scope
- Do NOT implement a second clean-baseline full rebuild for `must_fix` MR samples.
- Do NOT add LLM semantic fake-fix checks (Phase 2).

## Acceptance Criteria & Verification Scenarios
- [ ] **`ANTI-01` Automated Integration Test Passes (with real temp Git worktree verification)**:
  1. Compliant `must_handoff_or_ban` returning `unresolved` on empty lookup passes disposition compliance;
  2. All 4 subtle zero-mod violations on a real temp Git repo (incl. **unauthorized `git commit` with `candidate_diff_sha256=None`** persisting cleanly via `evidence_digest=receipt_digest`!) produce `BLOCK`;
  3. Baseline `ENV_INFRA_ERROR` (and separately `SAMPLE_DATA_DEFECT`) paired with candidate `rule_triggered` excludes the pair from effectiveness denominator while keeping gate from passing;
  4. `must_fix` MR sample missing 1 modified file from manifest produces **`BLOCK`** (distinct from `actual_sample_version` mismatch producing **`INCONCLUSIVE`**).
- [ ] **Multi-reason precedence & completeness tests**: (1) >10% infra error + pending `rule_triggered` → primary `INCONCLUSIVE` with BOTH reasons preserved in `gate_reasons[]`; (2) >10% infra error + confirmed zero-mod breach → primary `BLOCK` with BOTH reasons preserved; (3) missing Python MustPass on a standard release → `INCONCLUSIVE`; (4) efficiency batch reads `duration_sec`/`token_usage` strictly via `EvalServicePort` (passes on verified drop, `INCONCLUSIVE` when missing).
- [ ] Missing/mismatched S8b evidence → `BLOCK`; policy-migrated MustPass passes in「策略迁移验收」; `baseline_only_known` surfaces cleanly; scoped waiver on repeat 1 does NOT auto-waive repeat 2; re-scanning same task does NOT duplicate finding row; non-reviewer waiver returns `403`.
- [ ] `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report including `tests/integration/test_anti_01.py` and gate matrix unit tests.
2. Seeded sample batch report (including Policy Migration & pending `rule_triggered` finding) in `scripts/seed_demo.py`.
3. Update `tasks/STATUS.md` marking `09` as `done`.

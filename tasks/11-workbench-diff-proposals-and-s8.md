# 11: Workbench Git Diff Proposals, Profile Sync Alerts & S8a/S8b Pre-Checks (M4)

- **Milestone**: M4 · Skill Evolution Workbench & Release
- **Blocked by**: `10: Workbench Attribution Cards, Fingerprint Reuse & Scheme-3 Pattern Library`, `09: Verifiers, Anti-Fake-Fix 3-State Engine, Paired Gate & ANTI-01`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§4), `contracts/enums.md` (§2), `contracts/ports.md` (§0, §6, §7, §8), `contracts/api.md` (§5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§3, §4.4, §6)

## What to Build
Implement S7–S9 proposal generation, review linkage, and the 2-stage S8a/S8b offline pre-check engine inside `domains/workbench/`:
1. **S7 Git Diff Proposal Generator**:
   - Generates unified Git Diff proposals for Top 5–8 patterns (skipping patterns with active in-flight proposals) via `AgentRuntimePort.generate_git_diff` in an isolated worktree across generic Skill, enterprise extensions (Classification Profile, policy, output spec, case-source guide), and BWD KB repos;
   - Attaches `recommended_eval_tags` (aggregated into the release eval tag query);
   - When a proposal edits a Classification Profile disposition column, sets `modifies_profile_disposition=True` and populates `affected_eval_sample_ids[]` so reviewers confirm linked eval expected-disposition updates (feeding「策略迁移验收」).
2. **S8a/S8b Two-Stage Offline Pre-Check (`domains/workbench/s8_runner.py`)**:
   - Pins a verified clean baseline config `(verified_skill_commit, verified_eval_commit, sealed_evidence_ref + sha256, runtime_config, allowed_skips)`;
   - Executes strictly inside a **clean Git checkout worktree** and computes tree digests strictly from Git-tracked files (explicitly ignoring `.DS_Store` and untracked local junk);
   - **Explicit drift classification**: routes to `NEEDS_SPEC_REVIEW` (extracting impacted clauses from `behaviors.json` & `cases.json`) **ONLY when `catalog` reports explicit `requirement sources changed`**; any other exit-code-2 or non-zero error (e.g. duplicate case ID, malformed JSON) sets `status='s8a_blocked'` immediately;
   - **S8a cache reuse**: for pure KB or pure enterprise-config proposals where generic Skill tree, eval commit, spec, runtime config, and sealed evidence digests match the verified baseline, reuses the cached generic offline receipt (`cache_reused=True`) and runs only KB Git CI + local `OutputSpecValidator` + Profile/3%-SKILL-growth checks;
   - **S8b merged re-check**: after review approval, runs ALL 4 steps (`catalog`, `check`, `isolation --output <new_nonexistent_dir>`, `regression`) in full on the clean merged generic worktree, re-runs local `output_spec_validator` enterprise package validation on the final assembled enterprise bundle, computes both digests strictly via `kernel.digests.compute_tree_digest` (`generic_skill_sha256` matching `regression`, plus `enterprise_bundle_sha256`), and tags the immutable candidate Git commit via `KbGitPort.create_immutable_tag`.
3. Register idempotent weekly Celery beat task (`workbench.run_weekly_pipeline`) in `apps/worker/` (guarded by `idx_proposals_unique_active_week` so duplicate triggers NEVER create duplicate proposals for the same `(pattern_id, week_key)`; worker prepares isolated local worktrees before calling `AgentRuntimePort`), and expose `/api/v1/workbench/proposals`, `/api/v1/workbench/proposals/{proposal_id}/review` (reviewer-only), `/api/v1/workbench/s8b/verify`, `/api/v1/workbench/pipeline/run`, and `/api/v1/workbench/configs`.
4. **End-to-End S8b → Eval Gate Wiring**: in `apps/api` / `apps/worker`, pass the persisted S8b receipt (`s8b_receipt_id`, `s8b_passed`, `s8b_generic_skill_sha256`, `s8b_enterprise_bundle_sha256`) into `evaluation.facade` when freezing a standard release batch manifest.

## Explicitly Out of Scope
- Do NOT run live-model `evals/ci-self-healing` calibration pairs automatically in weekly S8.

## Acceptance Criteria & Verification Scenarios
- [ ] Against `fixtures/mini_skill_repo`:
  1. Editing managed `SKILL.md` triggers explicit `requirement sources changed` → `status='NEEDS_SPEC_REVIEW'` with impacted clause list;
  2. Injecting duplicate case ID (also exit code 2!) triggers `status='s8a_blocked'` (NOT `NEEDS_SPEC_REVIEW`);
  3. Placing `.DS_Store` in the workspace does NOT alter `generic_skill_sha256` or `enterprise_bundle_sha256`;
  4. Pure KB/enterprise proposal reuses S8a generic cache (`cache_reused=True`), while S8b still executes all 4 steps in full + enterprise package check on the merged bundle.
- [ ] **S8b → Gate End-to-End Test**: submitting an eval batch with a real passed S8b receipt matching both digests passes Gate Item 1; omitting S8b receipt or passing a mismatched digest produces `BLOCK`.
- [ ] Proposal modifying Profile disposition auto-links impacted `eval_samples`; weekly Celery task duplicate-trigger is idempotent; `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report proving all 4 S8a/S8b scenarios, `.DS_Store` digest immunity, and Profile disposition linkage.
2. Seeded pending Diff proposals (including 1 `NEEDS_SPEC_REVIEW` and 1 Profile-disposition change) in `scripts/seed_demo.py`.
3. Update `tasks/STATUS.md` marking `11` as `done`.

# 11b: Multi-Skill Workbench Isolation, Parameterized S8 Engine & Multi-Skill Demo Seed (M4)

- **Milestone**: M4 · Skill Evolution Workbench & Release
- **Blocked by**: `11a: Multi-Skill Registry, Dependency Bindings, Collector Routing & Tiered Evaluation`
- **Status**: `done`
- **Verification**: [Rework 3](../artifacts/acceptance/11b/rework-3/README.md) · seed preflight before ownership writes · `make test PYTEST_ARGS='tests/test_rework3_draft.py -vv -s --tb=short'` 2 passed · `make test` 1039 passed, 1 skipped, 9 warnings · `make arch-check`, `make openapi`, `make web-verify`, repeated `make seed` and `make demo-reset` on fresh and 11a databases passed.
- **Previous verification**: [Rework 2](../artifacts/acceptance/11b/rework-2/README.md) · 8 targeted passed · both joint test orders 194 passed, 1 skipped each · `make test` 1037 passed, 1 skipped, 9 warnings · `make arch-check`, `make openapi`, `make web-verify`, repeated `make seed` and `make demo-reset` on fresh and 11a databases passed. [Rework 1](../artifacts/acceptance/11b/rework-1/README.md) · [Initial evidence](../artifacts/acceptance/11b/README.md).
- **Context to Read**: `AGENTS.md`, `01_phase1_design/BWD_多Skill演进与分层分级评测增补设计.md`, `contracts/db/schema.sql`, `contracts/enums.md`, `contracts/ports.md`, `contracts/api.md`

## What to Build
Lift the `11a` default-Skill workbench gate and complete full **per-`skill_id` Workbench S3–S9 + S8a/S8b isolation**, retire the hand-rolled POSIX shell parser in `s8_checks.py`, and add a reproducible multi-Skill + tiered-eval demo seed (**zero new schema tables/columns beyond `11a`**; **KB `06`/`07` untouched**):

1. **Per-`skill_id` Workbench S3–S6 Isolation (`domains/workbench/`)**:
   - Partition **every** S3–S6 read/write path strictly by `skill_id` (taking `HealingTask.skill_id` as immutable truth):
     - **Attribution & Template Reuse (`attribution.py`)**: fingerprint/template reuse ONLY matches prior cards from the **same `skill_id`**;
     - **Pattern Discovery & Soft-Merge (`patterns.py` / `lifecycle.py`)**: rolling 4-week `>= 3` discovery counts tasks per `skill_id` (e.g., 2 tasks on Skill A + 2 identical-fingerprint tasks on Skill B MUST NOT merge into a 4-task pattern!); soft-merge (`POST /api/v1/workbench/patterns/merge`) rejects `source.skill_id != target.skill_id` with **`409`**;
     - **2-Week Observation Denominator (`lifecycle.py`)**: compute each pattern's baseline & post-release share strictly over non-excluded tasks belonging to **that pattern's `skill_id`** (distinct from Ticket `12`'s release-level lineage observation!);
     - **Weekly Overview, Patterns & Audit Queue (`weekly.py`, `apps/api/workbench.py`)**: support `?skill_id=` filter across `GET /workbench/overview/weekly`, `GET /workbench/patterns`, `GET /workbench/audit-sample`, `GET /workbench/proposals`, `GET /workbench/s8b/receipts`, `GET /workbench/configs`, and `POST /workbench/pipeline/run` (parameterless `workbench.run_weekly_pipeline` iterates all `status='active'` Skills independently in deterministic order; archived Skills stay readable historically without generating new automatic proposals).
     - Enforce `who.can_read(skill.access_scope)` alongside `allowed_products` / `allowed_projects` across all Skill-scoped Workbench endpoints.

2. **Per-Skill S7 / S8a / S8b Engine & Standalone vs Layered Skills (`s7.py`, `proposals.py`, `s8_runner.py`, `s8_offline.py`, `policy_migrations.py`, `adapters/skill_harness.py`)**:
   - **Replace Global Singleton `BWD_S8_*` Runtime Dependence**: load each Skill's `git_repo_id`, `skill_dir`, `eval_dir`, `sealed_evidence_path`, `verified_ref`, `verified_eval_ref`, `enterprise_repo_id`, `verified_enterprise_ref`, `allowed_skips`, and `runtime_config_json` from `public.skills` (validate repo allowlist, relative paths, no symlink escape, and ensure candidate Diffs cannot self-certify trusted `eval_dir` or `sealed_evidence_path`).
   - **Parameterize `adapters/skill_harness.py`**: accept configured `skill_dir` & `eval_dir` (defaulting to `skills/ci-self-healing` & `evals/ci-self-healing` so all 7 original harness contract tests remain 100% green).
   - **Standalone vs Layered Skills & Server-Bound Package Fetching**:
     - Layered Skill (`enterprise_repo_id IS NOT NULL`): preserves existing clean assembly (`skill_dir` + `enterprise_repo` → `bundle`), dual digests (`generic_skill_sha256` `packaged=False`, `enterprise_bundle_sha256` `packaged=True`), and full Profile/Policy/OutputSpec validation.
     - Standalone Single-Repo Skill (`enterprise_repo_id IS NULL`): validates `skill_dir` (and any optional in-dir Profile/Policy/OutputSpec), computes `generic_skill_sha256` (`packaged=False`) and `enterprise_bundle_sha256` (`packaged=True`, **non-null**), and creates an immutable candidate Tag on `skill.git_repo_id`.
     - **Server-Bound Candidate Fetch Coordinates**: update `apps/s8_gate.py`, `adapters/mock/eval_service_mock.py`, and `adapters/mock/bundles.py` so server-side S8b receipt binding injects `candidate_repo`, immutable `candidate_commit` / `candidate_tag`, and **`package_root`** (`"bundle"` for layered Skills vs `skill.skill_dir` for standalone Skills) into `skill_download_config`, and the eval host fetches & digests that exact package root (no hardcoded single `candidate_repo` or hardcoded `tree / "bundle"`!).
   - **`eval_dir IS NULL` Boundary (Exploration Only, No Standard Release)**:
     - Skills with `eval_dir IS NULL` may be registered, browsed, and evaluated in exploratory batches (`is_standard_release=False`), but `POST /workbench/s8b/verify` and standard release batch submission reject them with **`409`** (never forging `catalog_exit_code=0`).
   - **Single-Skill S8b Merge, Cache Key & `policy_migrations.py` Scope**:
     - `POST /workbench/s8b/verify` rejects mixing approved proposals from different `skill_id`s (`409`);
     - S8a cache key includes `skill_id`, pinned commits, `skill_dir`, `eval_dir`, `sealed_evidence_sha256`, `runtime_config_json`, and `allowed_skips`;
     - `policy_migrations.py` scopes affected samples using the **exact same Skill eligibility rules** as `domains/evaluation` (never scanning unrelated products' or Skills' samples);
     - KB-only proposals record their originating `skill_id` while building against the shared composite KB snapshot (never splitting KB by Skill).
   - **Retire 145-Line Hand-Rolled POSIX Shell Parser (`s8_checks.py`)**:
     - Single-entry `mr_pipeline` Skills (`supported_entry_scenarios == ['mr_pipeline']`) legally allow MR-specific scripts & env vars;
     - Multi-entry Skills (`len(supported_entry_scenarios) >= 2`) retain ONLY a **concise, deterministic static hygiene lint** (~25–35 lines: explicit `MR-only` / `仅适用于 MR` / unguarded `CI_MERGE_REQUEST_*` env vars), **removing `_bare_mr_guard` / `_SHELL_TOKEN`** and relying on the Skill's offline harness + `11a`'s per-declared-entry candidate-`pass` Gate rule for runtime multi-entry behavior;
     - Migrate old `test_round3_skill_risk.py` / `test_round4_closed_loop.py` hand-rolled parser assertions into clean multi-Skill behavioral tests (MR-only Skill allowed, multi-entry static hygiene lint, multi-entry Gate missing-passing-entry block, and `eval_dir=NULL` standard-release block).

3. **Multi-Skill & Tiered-Eval Demo Seed (Protecting `10a` Single-Skill Baseline!)**:
   - Preserve `10a`'s exact single-Skill baseline fixture & assertions (`363 tasks / 409 rounds / 363 MR / 363 cards / 8 patterns / 49 KB / ds-v1.0 96 samples / demo-gate-09=PENDING_REVIEW`, e.g., via `BWD_SEED_PROFILE=legacy` or clean isolated test profile) so zero `10a` regression tests lose coverage;
   - Add the default rich **Multi-Skill demo seed** (idempotent `make seed` + clean `make demo-reset`, preserving non-demo rows) featuring:
     1. **`ci-self-healing`** (active, `mr_pipeline` global binding — keeping the 363-task MR history, `ds-v1.0` & `demo-gate-09=PENDING_REVIEW` intact);
     2. **`ci-self-healing-local`** (active, **replacing** the legacy default's `local_compile` + `local_log_download` global bindings so active bindings never collide — multi-entry standalone/layered local Skill with real fixtures);
     3. **`alpha-core-version`** (active, `access_scope='project:alpha/core'`, `version_pipeline` + repo-level override demonstrating `repo > project > product > global` precedence);
     4. **`ds-v2.0`** frozen tiered dataset (combining `generic` P0 benchmark samples + `product`/`project`/`repo` samples across `alpha`/`beta`/`gamma`) + a separate ready **`PASS`** standard batch (without turning `demo-gate-09` green) and 1 archived historical Skill proving historical reads remain intact.

## Explicitly Out of Scope
- Do NOT implement `domains/release/` (Ticket `12`) or alter `domains/kb/` (`06`/`07`).
- Do NOT add new tables/columns beyond `11a` (`schema.sql` / ORM / Alembic must remain zero-diff vs `11a`!).

## Acceptance Criteria & Verification Scenarios
- [x] **Full Per-Skill Workbench Isolation**:
  1. Two tasks on Skill A + two identical-fingerprint tasks on Skill B do NOT trigger a 4-task pattern, do NOT reuse each other's attribution templates, and CANNOT soft-merge (`409`);
  2. Weekly observation denominator for Skill A excludes Skill B's traffic; parameterless `workbench.run_weekly_pipeline` processes all active Skills independently and skips archived Skills;
  3. Cross-Skill S8b merge returns `409`; `policy_migrations.py` only inspects samples eligible for the proposal's `skill_id`; private Skill (`project:alpha/core`) is invisible (`404`) to unauthorized product B callers across proposals, patterns, configs, and S8b receipts.
- [x] **Parameterized S8, Standalone Skill & Retired Shell Parser**:
  1. All 7 existing `mini_skill_repo` harness contract tests stay green;
  2. Single-entry MR Skill with `CI_MERGE_REQUEST_IID` / MR-only script passes S8a & S8b cleanly;
  3. Standalone single-repo Skill (`enterprise_repo_id=NULL`) produces valid immutable Tag + non-null `generic_skill_sha256` & `enterprise_bundle_sha256`, **AND dispatching a real eval trial from that receipt reads back `actual_enterprise_bundle_sha256 == receipt.enterprise_bundle_sha256`**;
  4. `eval_dir=NULL` Skill can run exploratory batches (`is_standard_release=False`) but is blocked (`409`) from S8b / standard release;
  5. Multi-entry Skill static hygiene lint stays concise (no `_bare_mr_guard` shell parser), real multi-entry standard release enforces ≥1 host-verified candidate-`pass` effective trial per declared entry, **AND at least 1 real behavioral test checks out the final merged candidate Git Tag and executes a local entry check in a clean non-MR environment (proving exit 0 on local entry while a broken merged candidate fails)**;
  6. **End-to-End Multi-Skill Minimum Sign-Off Chain**: same frozen dataset + **two Skills each holding real S8b receipts submitting real standard HTTP batches** + repo re-binding proves: new tasks follow new binding, old tasks & frozen batches stay immutable, Skill A's S8b receipt cannot evaluate/release Skill B (`409`, 0 trials), and missing host-verified entry passing evidence blocks `PASS`.
- [x] **Seed Idempotency & Zero Schema Diff vs `11a`**: `make seed` repeated is idempotent, `make demo-reset` restores demo state without touching non-demo data, legacy `10a` assertions remain verified, and `schema.sql` / ORM / Alembic have 0 diff vs `11a`.
- [x] `make arch-check`, `make openapi`, `make web-verify`, and `make test` ALL pass.

## Mandatory Codex Deliverables
1. Evidence bundle under **`artifacts/acceptance/11b/`** (`rework-N/` if needed):
   - **Core logs & proofs**: `README.md`, `files.txt`, `source-lines.log` (hand-written changed source files ≤ 350 lines), `schema-zero-diff.log` (vs `11a`), `kb-zero-diff.log` (`domains/kb/` zero-diff), `red.log` vs `targeted.log` (exact command on line 1), `harness.log` (7/7), `arch-check.log`, `openapi.log`, `web-verify.log`, `seed.log`, `seed-reset.log` (repeated `make seed` idempotency + `make demo-reset` restoration + `10a` baseline parity), and `test.log`;
   - **Real request/response JSON snapshots**: `multi-skill-isolation.json` (incl. two Skills each holding real S8b receipts submitting standard HTTP batches against the same dataset + final candidate Tag non-MR local execution proof), `standalone-skill-s8b.json` (incl. dispatched trial readback verifying `actual_enterprise_bundle_sha256 == receipt.enterprise_bundle_sha256`), `mr-only-skill-pass.json`, `no-harness-409.json`, and `seed-multi-skill.json`.
2. Submit `11b` as `in_review` in this ticket and `tasks/STATUS.md` and stop for acceptance.

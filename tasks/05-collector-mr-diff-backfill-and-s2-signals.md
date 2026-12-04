# 05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate (M1)

- **Milestone**: M1 · Shared Engineering Data Collector
- **Blocked by**: `04: Collector T+0 BA Ingestion, 4-Layer Storage & 6-Chapter Report Parser`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§1), `contracts/enums.md` (§2), `contracts/ports.md` (§2, §8), `contracts/api.md` (§2), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§4.1), `01_phase1_design/BWD_评测工程与既有评测服务收编改造方案.md` (§2.2, §5.2 ANTI-02)

## What to Build
Complete `domains/collector/` with BWD-computed per-repo human Diff backfill, periodic Celery beat backfill registration, and the S2 multi-label signal engine:
1. **T+3~7+ Per-Repo MR Backfill via `CodeHostMrPort`**: since human Diffs are NOT in BA, query MR lifecycle by globally unique `(repo_id, mr_iid)` receiving per-repo commit ranges `repo_ranges[]`; for each affected repo compute the human net incremental Diff comparing **`failed_sha → green_sha`** (falling back to **`failed_sha → source_head_sha`** when `green_sha` is unavailable — NEVER diffing directly against target-branch `merged_sha`!), persist `repo_diff_ranges` and `human_modified_files` as `[{repo_id, path}]`, archive Diff to `ObjectStoragePort`, and upsert `mr_backfill_events` **idempotently by original `healing_task_id`**.
2. **S2 Layer-1 T+0 Objective Signal Tagger**: compute `signal_tags[]` with round-scoped `<TAG>@round{k}` preservation:
   - `FAKE_FIX_RULE_TRIGGERED` (accepts rule-hit facts passed in via facade/callback — single scanner lives in `domains/evaluation`, Ticket 09), `MANIFEST_ERROR`, `LOCAL_PASS_OUTER_FAIL@round{k}`, `TIMEOUT_FAIL`, `TIMEOUT_SUCCESS` (objective fact only), **`MULTI_ROUND_SUCCESS` (when outer `success` is achieved on round `k >= 2`, i.e., total rounds >= 2 and final outer status is `success`)**, `STD_FLOW_TO_ADVISED` (neutral pending attribution), `POLICY_EXPECTED_HANDOFF` (recognizing BOTH compliant `repair_advised` AND compliant `unresolved` under policy ban or lookup-only with zero cases), `UNRESOLVED` (non-policy-expected unresolved), `SINGLE_ROUND_CLEAN_PASS`.
3. **S2 Layer-2 T+N Confidence Post-Labels** (only when `diff_extract_status == 'extracted'`; `repair_advised` free text remains `N/A`): compute `ACCEPTED_CLICK`, `SUSPECTED_MANUAL_ADOPT`, `SUSPECTED_HUMAN_MODIFIED`, `SUSPECTED_REPLACED`, `NO_FOLLOWUP`.
4. Register idempotent periodic Celery beat job (`collector.sync_mr_backfill`) in `apps/worker/`, expose `POST /api/v1/collector/sync/mr-backfill`, and extend `scripts/seed_demo.py` to seed **300–500 realistic production tasks distributed across 4–6 weekly buckets** (spanning 3 products `alpha/beta/gamma`, Java/C++/Python/Go, Wiki-era + BWD-era, multi-round/timeout/all signal tags, multi-repo `pom.xml`, and all post-adoption labels) so Menu ① trend charts and Menu ⑤ audit tables look genuinely rich during live demos.

## Explicitly Out of Scope
- Do NOT implement S4 LLM/Agent attribution or pattern clustering yet (Ticket 10).
- Do NOT duplicate deterministic fake-fix scanning rules inside `collector` (single scanner lives in `domains/evaluation`, Ticket 09).

## Acceptance Criteria & Verification Scenarios
- [ ] **`ANTI-02` Automated Integration Test Passes**: ingest a Wiki-era task (`release_id=None, bwd_snapshot_id=None, case_source_type='corp_wiki'`) with Round 1 `local_verified` + outer `failed` and Round 2 `timeout_30m` missing report + outer `success` + missing manifest, followed by a >7-day late MR merge backfill → verify clean archival, exact full signal tag set **`{"LOCAL_PASS_OUTER_FAIL@round1", "TIMEOUT_SUCCESS", "MULTI_ROUND_SUCCESS", "MANIFEST_ERROR"}`**, `diff_extract_status='failed_missing'`, and idempotent single-task update on late merge.
- [ ] **Two-repo independent Git history test**: MR touching `pom.xml` in 2 independent repos PLUS an unrelated commit merged onto the target branch produces distinct per-repo `repo_diff_ranges` & `[{repo_id, path}]` entries with ZERO unrelated target-branch lines in the computed human Diff.
- [ ] Compliant `must_handoff_or_ban` task returning `unresolved` (empty case hit) receives `POLICY_EXPECTED_HANDOFF`, NOT `UNRESOLVED`; passing a known rule-hit fact attaches `FAKE_FIX_RULE_TRIGGERED`.
- [ ] Periodic Celery `sync_mr_backfill` duplicate-trigger test is idempotent; `make seed`, `make test`, `make arch-check`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. Dedicated `pytest` pass log for `tests/integration/test_anti_02.py` plus S2 unit tests.
2. Verified `scripts/seed_demo.py` run output showing seeded collector tasks.
3. Update `tasks/STATUS.md` marking `05` as `done`.

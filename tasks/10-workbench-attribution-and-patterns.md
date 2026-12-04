# 10: Workbench Attribution Cards, Fingerprint Reuse & Scheme-3 Pattern Library (M4)

- **Milestone**: M4 · Skill Evolution Workbench & Release
- **Blocked by**: `05: T+3~7+ Human Diff Backfill, S2 Multi-Label Signals & ANTI-02 Gate`, `07: KB 5-Filter Retrieval, Local Embed/Rerank, Dual Toolbox CLI/MCP & ANTI-03`
- **Status**: `ready-for-agent`
- **Context to Read**: `AGENTS.md`, `contracts/db/schema.sql` (§4), `contracts/enums.md` (§2), `contracts/ports.md` (§6), `contracts/api.md` (§3, §5), `01_phase1_design/BWD_自愈Skill演进工作台设计方案.md` (§4.2–§4.4, §5)

## What to Build
Implement S3–S6 of `domains/workbench/` (exposed via `facade.py`):
1. **S3 Force-Majeure Filtering & Primary-Category Bucketing**: exclude confirmed infra/permission/flaky tasks from clustering (count separately in weekly report); bucket remaining tasks by `primary_category` (retaining `all_categories[]`).
2. **S4 Multi-Round Attribution Cards with Fingerprint Reuse & Weekly Audit Sampling Cap**:
   - Before invoking `AgentRuntimePort`, check if an existing verified `attribution_cards` entry matches `(primary_category, error_fingerprint)` with unchanged context features → reuse template (`reused_from_card_id`) to control inference cost; invoke `AgentRuntimePort` (local stub / `icode` / enterprise Coding Agent) only for new fingerprints, version-impacted tasks, and low-confidence cases;
   - Select weekly attribution audit queue with a **fixed cap of 15–20 cards/week** (stratified by high-risk categories and low confidence — NOT 10% linear scaling).
3. **S5–S6 Scheme-3 Persistent Pattern Library**:
   - Match within `primary_category` via fingerprint + `signal_tags` + `attribution_type`, then semantic confirmation via `AgentRuntimePort`; rolling 4-week threshold ≥ 3 creates a new pattern, while `confirmed_violation` and `MANIFEST_ERROR` create a pattern on a **single occurrence**;
   - Compute priority score (`occurrences_4w × severity_weight × improvability × trend_factor`);
   - Full pattern state machine (`emerging → persistent → rising → proposed → released_observing → resolved / not_improved → regressed`, plus `ignored`) distinguishing `not_improved` vs `regressed`;
   - **Soft-merge ONLY** (`merged_into_pattern_id` pointer, preserving old `pattern_id` rows forever without physical deletion); expose `workbench.facade.get_pattern_titles(pattern_ids)` (for `apps/api` KB graph enrichment) AND **`workbench.facade.mark_released(release_id, proposal_ids, activated_at)` / `revert_released(release_id, proposal_ids)`** (for `apps/worker` post-release & rollback state transitions into `released_observing` with `observation_started_at = activated_at`, avoiding `release → workbench` coupling!).
4. Expose `/api/v1/workbench/overview/weekly`, `/api/v1/workbench/patterns`, `PATCH /api/v1/workbench/patterns/{pattern_id}` (ignore / status update, reviewer-only), `/api/v1/workbench/patterns/merge`, `GET /api/v1/workbench/audit-sample`, and **`POST /api/v1/workbench/audit-sample/{card_id}`** (reviewer-only grading persisting `human_audit_accurate`, `human_audit_note`, and updating weekly attribution accuracy).

## Explicitly Out of Scope
- Do NOT build historical version snapshots for dynamic pattern display attributes (Phase 1 boundary).
- Do NOT implement pattern splitting (excluded from Phase 1) or S7/S8 yet (Ticket 11).

## Acceptance Criteria & Verification Scenarios
- [ ] Running S4 on 25 tasks where 15 share an already-verified normalized `error_fingerprint` invokes `AgentRuntimePort` ONLY for the 10 new/changed tasks and records `reused_from_card_id` on the other 15.
- [ ] Running weekly audit sampling on 600 tasks selects between 15 and 20 cards (strictly capped, never 60); **`POST /api/v1/workbench/audit-sample/{card_id}`** persists `human_audit_accurate` & `human_audit_note`, updates accuracy metrics, and rejects non-reviewers (`403`).
- [ ] Single `MANIFEST_ERROR` or `confirmed_violation` creates a pattern immediately; regular error needs ≥ 3 occurrences in 4 weeks; `mark_released` / `revert_released` cleanly updates linked patterns (`released_observing`, `observation_started_at`).
- [ ] **Cross-domain `ANTI-03` Pattern Soft-Merge Replay Test**: soft-merge `PAT-002` into `PAT-001` and rename `PAT-002`, then query a historical KB snapshot graph via HTTP `POST /api/v1/kb/tools/graph` → verify `PAT-002` remains the exact original graph anchor topology (NOT collapsed into `PAT-001`) while `apps/api` enriches its current display title via `workbench.facade`.
- [ ] `PATCH /api/v1/workbench/patterns/{pattern_id}` enforces `is_bwd_reviewer=True`; `make arch-check`, `make test`, and `make openapi` pass.

## Mandatory Codex Deliverables
1. `pytest` pass report covering fingerprint reuse count, 15–20 audit cap, single-item safety pattern creation, state transitions (`not_improved` vs `regressed`), and soft-merge integrity.
2. Extended `scripts/seed_demo.py` seeding 8 patterns across statuses + weekly audit cards.
3. Update `tasks/STATUS.md` marking `10` as `done`.

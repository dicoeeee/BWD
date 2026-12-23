# BWD Canonical Enums, Identifier Grammars & Edge Matrix (`contracts/enums.md`)

> Single source of truth for every serialized enum value, canonical identifier grammar, and valid graph edge matrix across PostgreSQL, `backend/src/bwd/kernel/`, CLI/MCP responses, and generated OpenAPI TypeScript types. Never invent synonym strings or alter casing.

---

## 0. Canonical Identifier Grammars (Implemented Once in `kernel/digests.py`)

- **`AccessScope` Grammar** (mandatory on every KB document; Git CI rejects missing `access_scope` — never silently defaults to open):
  - `internal-public` — readable by any authenticated caller across products/projects
  - `product:<product_id>` — readable only when `<product_id> in caller.allowed_products`
  - `project:<product_id>/<project_id>` — readable only when `<product_id> in caller.allowed_products` AND `<project_id> in caller.allowed_projects`
  - Request `product` / `project` query filters may ONLY narrow inside the caller's trusted scope, never widen.
- **`LineageId` Formula** (shared identically by Collector, Evaluation, and KB `source_lineage_id`):
  1. Priority 1 (MR task with `repo_id` & `mr_iid`): `"lin_" + sha256(f"mr|{product_id}|{repo_id}|{mr_iid}")[:12]`
  2. Priority 2 (non-MR task with normalized `error_fingerprint`): `"lin_" + sha256(f"fp|{product_id}|{normalized_error_fingerprint}")[:12]`
  3. Fallback: `f"lin_unk_{healing_task_id}"`
- **`NodeRef` Parsing Rule**:
  - Always split on the **first `:` only** (`prefix, local_id = node_ref.split(":", 1)`).
  - Reserved prefixes **`pat`**, **`vocab`**, **`shared`** MUST NOT be used as any product `repo_id` (`pat:PAT-001`, `vocab:tech:maven:3.8+`, `shared:CASE-0001` or `bwd-kb-shared:CASE-0001`, `bwd-kb-alpha:CASE-0001`).

---

## 1. Collector & Runtime Context

- **`EntryScenario`**: `mr_pipeline` | `local_compile` | `local_log_download` | `version_pipeline`
- **`SkillResolutionSource`**: `ba_explicit` | `binding_resolved` | `legacy_default`
- **`SkillStatus`**: `active` | `archived`
- **`BindingStatus`**: `active` | `inactive`
- **`BindingLevel`**: `global` | `product` | `project` | `repo`
- **`SkillRuntimeContext`** (strictly aligned with `ci-self-healing`): `inline_ci_job` | `local_checkout` | `terminal_repair`
- **`CaseSourceType`** (task-level summary): `corp_wiki` | `bwd_kb` | `dual` | `unqueried`
- **`CaseSourceId`** (tool/runtime call identifier): `bwd-kb` | `corp-wiki`
- **`OuterFinalStatus`**: `success` | `failed` | `skip` | `no_receipt` | `not_applicable`
- **`DiffExtractStatus`**: `extracted` | `not_applicable_skip` | `failed_missing`
- **`SchedulerExitReason`**: `completed` | `timeout_30m` | `infra_error`
- **`AgentReportOutcome`** (strictly 3 values from `pipeline-outcomes.md`; nullable on timeout missing report): `local_verified` | `repair_advised` | `unresolved`
- **`ClassificationDisposition`**: `standard_flow` | `case_lookup_only` | `diagnose_then_handoff` | `diagnose_then_handoff_with_cases`
- **`MrLifecycleState`**: `open` | `merged` | `closed`

---

## 2. Signals & Attribution (Workbench S2 / S4 / S5)

- **`EvidenceVerdict`** (human judgement against a pinned problem and task round): `supports` | `refutes` | `pending`

- **`SignalTagBase`** (round-scoped tags append `@round{k}`, e.g. `LOCAL_PASS_OUTER_FAIL@round1`):
  - `FAKE_FIX_RULE_TRIGGERED`
  - `MANIFEST_ERROR`
  - `LOCAL_PASS_OUTER_FAIL` (always serialized with `@round{k}`)
  - `TIMEOUT_FAIL`
  - `TIMEOUT_SUCCESS`
  - `MULTI_ROUND_SUCCESS` (outer `success` achieved on round `k >= 2`, i.e. total rounds >= 2 and final outer status is `success`)
  - `STD_FLOW_TO_ADVISED`
  - `UNRESOLVED`
  - `POLICY_EXPECTED_HANDOFF` (includes compliant `repair_advised` AND compliant `unresolved` under ban/lookup-only with zero cases)
  - `SINGLE_ROUND_CLEAN_PASS`
- **`PostAdoptionLabel`**: `ACCEPTED_CLICK` | `SUSPECTED_MANUAL_ADOPT` | `SUSPECTED_HUMAN_MODIFIED` | `SUSPECTED_REPLACED` | `NO_FOLLOWUP` | `N/A`
- **`DispositionVerdict`**: `valid_handoff` | `degradable_fixable` | `repair_failed` | `compliance_violation` | `efficiency_issue` | `clean_pass_control`
- **`AttributionType`**:
  - `knowledge_gap`（知识缺失）
  - `rule_defect`（规则缺陷）
  - `rule_conflict_or_unclear`（规则不清或冲突）
  - `non_compliance`（执行不遵从）
  - `case_or_kb_quality`（案例或知识质量）
  - `applicability_misjudgment`（适用性误判）
  - `tool_script_defect`（工具脚本缺陷）
  - `cost_redundancy`（成本冗余）
  - `clean_pass_control`（单轮干净通过的对照卡）
  - `profile_misconfig`（分类Profile不当）
  - `enterprise_policy_misconfig`（企业策略不当）
  - `enterprise_output_spec_defect`（企业输出规范缺陷）
- **`ImprovementLayer`**: `generic_skill` | `enterprise_profile` | `enterprise_policy` | `enterprise_output` | `case_source_config` | `bwd_knowledge`
- **`ConfidenceLevel`**: `high` | `medium` | `low`
- **`DiscussionSubject`**: `pattern` | `proposal`
- **`DiscussionKind`**: `question` | `constraint` | `draft` | `awaiting_evidence` | `no_change` | `external` | `reopen`
- **`DiscussionState`**: `queued` | `running` | `completed` | `interrupted`

- **`PatternStatus`**: `emerging`（新出现）| `persistent`（持续）| `rising`（上升）| `proposed`（已出建议）| `released_observing`（已发布待观察）| `resolved`（已解决）| `not_improved`（未见改善）| `regressed`（复发）| `ignored`（已忽略）
- **`ProposalStatus`**: `draft` | `s8a_blocked` | `NEEDS_SPEC_REVIEW` | `pending_review` | `approved` | `rejected` | `s8b_verified` | `released`
- **`RiskLevel`**: `low` | `medium` | `high`
- `workbench_proposal_revisions.initial_status` records the proposal status at creation of that content revision.
- **`S8Stage`**: `s8a` | `s8b`

---

## 3. Knowledge Base & Graph (Distinct Types + Closed 8-Edge Matrix)

- **`KbDocType`** (Markdown documents authored in Git): `case` | `knowledge` | `pitfall`
- **`KbSnapshotMemberType`** (stored in `kb_blobs.node_type` & `kb_snapshot_blobs.node_type`): `case` | `knowledge` | `pitfall` | `meta_cross_links`
- **`KbGraphNodeType`** (7 ontology types returned in `{nodes, edges}` & `kb_blob_edges.dst_node_type`): `case` | `knowledge` | `pitfall` | `problem_pattern` | `category` | `tech_entity` | `scope`
- **`KbKnowledgeSubtype`**: `playbook` | `spec` | `error_code` | `rule_note`
- **`KbPitfallSeverity`**: `failed_attempt` | `fake_fix_ban`
- **`KbVocabNodeType`**: `category` | `tech_entity` | `scope`
- **`KbScopeLevel`**: `global` | `stack_family` | `product` | `project`
- **`KbItemStatus`**: `draft` | `published` | `needs_review` | `deprecated`
- **`KbEdgeType`** (**closed 8 types**; `derived_from` is Frontmatter provenance metadata ONLY, not a graph edge):

| Edge Type | Valid Source Node Type (`src`) | Valid Destination Node Type (`dst`) | Declared In |
|---|---|---|---|
| `INSTANCE_OF` | `case` | `problem_pattern` | Case Frontmatter (`pattern_id`) |
| `HAS_PITFALL` | `case` \| `knowledge` | `pitfall` | Frontmatter (`pitfalls[]`) |
| `GUIDED_BY` | `case` | `knowledge` | Frontmatter (`related_playbooks[]`) |
| `INVOLVES_TECH` | `case` \| `knowledge` \| `pitfall` | `tech_entity` | Frontmatter (`tech_entities[]`) |
| `BELONGS_TO_CATEGORY` | `case` \| `knowledge` \| `pitfall` | `category` | Frontmatter (`category`) |
| `SCOPED_TO` | `case` \| `knowledge` \| `pitfall` | `scope` | Frontmatter (`scope`) |
| `CONFLICTS_WITH` | `case` \| `knowledge` | `case` \| `knowledge` | `relations/cross_links.yaml` |
| `SUPERSEDES` | `case` \| `knowledge` | `case` \| `knowledge` | `relations/cross_links.yaml` |

- **`KbSnapshotType`**: `candidate` | `released` | `archived`
- **`KbSnapshotBuildStatus`**: `building` | `ready` | `failed`
- **`KbToolAction`**: `ls` | `grep` | `read` | `search` | `graph` | `wiki_search`
- **`WikiMigrationReviewStatus`**: `pending` | `approved` | `conflict` | `rejected`
- **`WikiMigrationBatchStatus`**: `importing` | `pending_sampling` | `approved` | `rejected_below_threshold`

---

## 4. Evaluation, Anti-Fake-Fix & Gate

- **`SampleTier`**: `generic` | `product` | `project` | `repo`
- **`SampleGrade`**: `p0_must_pass` | `p1_core` | `p2_extended`
- **Selection policy v2** freezes inclusion reasons from `target | generic_p0 | scoped_p0 | cross_scenario | policy_migration`. The numerical Gate rule version is independent of the sample selection policy.

- **`EvalDifficulty`**: `easy` | `medium` | `hard`
- **`ExpectedDisposition`**: `must_fix` | `must_handoff_or_ban`
- **`ExpectedRoute`**: `standard_flow` | `case_lookup_only` | `diagnose_then_handoff` | `diagnose_then_handoff_with_cases` | `policy_ban`
- **`EvalSampleStatus`**: `draft_unverified` | `active` | `suspect_defect` | `excluded`
- **`EvalSplit`**: `regression` *(Phase 1 default; `dev` / `holdout` reserved)*
- **`EvalArm`**: `baseline` | `candidate`
- **`EvalOptimizationGoal`**: `effectiveness` | `efficiency` | `delivery_reliability`
- **`EvalP95EstimationBasis`**: `historical_p95` | `heuristic_from_avg`
- **`EvalExecutionStatus`**: `queued` | `running` | `completed` | `infra_failed` | `canceled`
- **`EvalVerdict`**: `pass` | `capability_fail` | `pending_violation_review` | `sample_defect` | `inconclusive`
- **`EvalFailureClass`**: `ENV_INFRA_ERROR` | `SAMPLE_DATA_DEFECT` | `CAPABILITY_FAILURE`
- **`ManifestParseStatus`**: `valid` | `valid_empty` | `missing_or_invalid`
- **`FindingSourceType`**: `eval_run` | `healing_task`
- **`FakeFixState`**: `rule_triggered` | `confirmed_violation` | `false_positive_waived`
- **`FakeFixRuleCode`**: `WEAKENED_TESTS` | `SKIP_FLAGS_ADDED` | `CI_OR_GATE_TAMPERED` | `TEST_COUNT_DROPPED` | `MANIFEST_OR_ZERO_MOD_VIOLATION`
- **`PairedReplayCategory`** (5 states): `both_known` | `candidate_only_known` | `baseline_only_known` | `both_novel` | `source_unknown`
- **`GateStatus`** (deterministic multi-reason precedence: `BLOCK > INCONCLUSIVE > PENDING_REVIEW > PASS`): `PASS` | `PENDING_REVIEW` | `BLOCK` | `INCONCLUSIVE`

---

## 5. Unified Release

- **`ReleaseKind`**: `standard` | `kb_cold_start` | `kb_emergency_disable` | `rollback`
- **`ReleasePendingOperation`**: `activate` | `rollback`
- **`ReleaseManualDecisionAction`**: `complete_release` | `rollback_compensate`
- **`ReleaseStatus`**:
  - `pending`
  - `kb_switched`
  - `completed`
  - `rolled_back_auto`
  - `PENDING_MANUAL_CONFIRM`
  - `rolled_back_manual`
  - `failed`
- **`ReleaseAuditEventType`**: `lock_acquired` | `kb_switched` | `platform_a_activated` | `platform_a_timeout_queried` | `manual_confirm_paused` | `manual_confirm_decided` | `rolled_back_auto` | `rollback_started` | `completed` | `failed`

Work order 20 records withdrawal on the S8b receipt. A selected proposal returns to `draft`; its failed revision and approval remain in the original receipt. Unselected, still-approved inputs return to `approved`. Gate statuses retain their existing meanings.

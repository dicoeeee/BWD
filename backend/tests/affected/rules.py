"""Reviewed dispatch contracts. Keys use repository paths, values use pytest IDs."""

type Rules = dict[tuple[str, str], tuple[str, ...]]

APPS = "backend/src/bwd/apps/"
API = APPS + "api/"
WORKER = APPS + "worker/main.py"
DOMAINS = "backend/src/bwd/domains/"
GRAPH = "POST /api/v1/kb/tools/graph"
# Reviewed registration edges from a handler to the shared app factory.
ROUTERS = {API + "kb_tools.py": API + "kb.py", API + "kb.py": API + "main.py"}
HANDLERS = {(API + "kb_tools.py", "/tools/graph"): GRAPH}
ANTI_01 = "tests/integration/test_anti_01.py"
ANTI_02 = "tests/integration/test_anti_02.py"
ANTI_04 = "tests/integration/test_anti_04.py"
PLATFORM = "tests/contracts/test_platform_a.py"
CONTROLS = "tests/release/test_controls.py"
SEED = "tests/release/test_release_seed.py"
RECOVERY = "tests/release/test_recovery.py"
LOCK_ORDER = "tests/release/test_release_lock_order.py"
POLICY = "tests/release/test_policy.py"
OBSERVE = "tests/release/test_observation.py"
KB_RELEASE = "tests/release/test_kb_release.py"
ADMISSION = "tests/release/test_release_admission.py"
SCOPE = "tests/release/test_release_scope.py"
ANTI_03 = "tests/integration/test_anti_03.py"
AUTH = "tests/contracts/test_auth.py"
BOOT = "tests/contracts/test_bootstrap.py"
S8 = "tests/workbench/test_s8_merged_checks.py"
RULES: Rules = {
    (APPS + "bootstrap.py", "DI ports"): (BOOT, AUTH, PLATFORM, ANTI_04, CONTROLS),
    (APPS + "bootstrap.py", "DI build_releases"): (
        ANTI_04,
        PLATFORM,
        RECOVERY,
        LOCK_ORDER,
        POLICY,
        OBSERVE,
        KB_RELEASE,
        ADMISSION,
        SCOPE,
        SEED,
    ),
    (APPS + "release_hooks.py", "DI S8b completion"): (
        ANTI_04,
        S8,
        POLICY,
        RECOVERY,
        LOCK_ORDER,
        ADMISSION,
        SCOPE,
    ),
    ("scripts/seed_release.py", "SUBPROCESS release replay"): (SEED, ANTI_04, PLATFORM),
    (APPS + "s8_gate.py", "DI S8"): (S8, ANTI_01, "tests/workbench/test_s8_gate.py"),
    (DOMAINS + "workbench/_internal/s8_checks.py", "DI merged package"): (
        S8,
        ANTI_01,
        "tests/contracts/test_skill_harness.py",
    ),
    (DOMAINS + "evaluation/_internal/output_spec_validator.py", "DI manifest"): (
        ANTI_01,
        "tests/contracts/test_eval_runs.py",
    ),
    (WORKER, "SUBPROCESS celery"): ("tests/test_worker_logging.py",),
    ("scripts/seed_demo.py", "SUBPROCESS seed"): (
        SEED,
        "tests/test_demo_seed.py",
        "tests/test_multi_skill_seed.py",
        "tests/test_rework1_seed.py",
        "tests/test_rework2_patterns.py",
        "tests/test_rework3_draft.py",
        "tests/evaluation/test_rework_cost_wiki_seed.py",
        "tests/kb/test_seed_baseline.py",
        "tests/workbench/test_rework_seed.py",
        "tests/ticket11a/test_seed.py",
        "tests/kb/test_seeded_tool_smoke.py",
        "tests/evaluation/test_demo_pool.py",
    ),
    ("scripts/migrate_scratch.py", "SUBPROCESS migrate"): ("tests/db/test_isolation.py",),
    (API + "kb_tools.py", GRAPH): (
        "tests/ticket11c/test_graph.py",
        "tests/workbench/test_anti_03_replay.py",
        ANTI_03,
        "tests/kb/test_seeded_tool_smoke.py",
        "tests/kb/test_lifecycle_search.py::test_active_switch_removes_from_all_tools_and_inline",
        AUTH,
        "tests/contracts/test_api_errors.py",
    ),
}


def routes(file: str, prefix: str, entries: str, *targets: str) -> None:
    for entry in entries.strip().split():
        method, _, path = entry.partition(":")
        RULES[API + file + ".py", f"{method} {prefix}{path}"] = targets


routes(
    "main",
    "",
    "GET:/healthz GET:/readyz",
    CONTROLS,
    "tests/contracts/test_health.py",
    "tests/contracts/test_pg_deadline.py",
    "tests/contracts/test_api_errors.py",
)
routes(
    "collector",
    "/api/v1",
    """
POST:/collector/sync/ba POST:/collector/sync/mr-backfill GET:/audit/tasks
GET:/audit/tasks/{healing_task_id}
""",
    "tests/collector/test_entries.py",
    ANTI_02,
    "tests/contracts/test_ba.py",
    "tests/contracts/test_code_host.py",
    AUTH,
)
routes(
    "kb",
    "/api/v1/kb",
    """
GET:/snapshots POST:/snapshots/build GET:/items/{repo_id}/{node_id}
PUT:/items/{repo_id}/{node_id} POST:/items/{repo_id}/{node_id}/promote
GET:/items/{repo_id}/{node_id}/diff
""",
    "tests/kb/test_http.py",
    "tests/kb/test_web.py",
    KB_RELEASE,
    "tests/contracts/test_kb_git.py",
    ANTI_03,
    AUTH,
)
routes(
    "kb_tools",
    "/api/v1/kb",
    """
POST:/tools/ls POST:/tools/grep POST:/tools/read POST:/tools/search POST:/tools/wiki_search
POST:/search POST:/graph
""",
    "tests/kb/test_tool_budget.py",
    "tests/kb/test_web.py",
    "tests/kb/test_lifecycle_search.py",
    "tests/kb/test_seeded_tool_smoke.py",
    ANTI_03,
    AUTH,
)
routes(
    "kb_tools",
    "/api/v1/kb",
    """
POST:/wiki-migrations/batches GET:/wiki-migrations/batches/{batch_id} GET:/wiki-migrations
GET:/wiki-migrations/{migration_id} POST:/wiki-migrations/{migration_id}/decision
""",
    "tests/kb/test_wiki_migrations.py",
    "tests/kb/test_web.py",
    "tests/contracts/test_corp_wiki.py",
    AUTH,
)
routes(
    "workbench",
    "/api/v1/workbench",
    """
GET:/overview/weekly GET:/patterns POST:/patterns/merge PATCH:/patterns/{pattern_id}
GET:/audit-sample POST:/audit-sample/{card_id} GET:/proposals POST:/proposals
POST:/proposals/{proposal_id}/review GET:/s8b/receipts POST:/s8b/verify GET:/configs
POST:/pipeline/run
""",
    "tests/workbench/test_weekly.py",
    "tests/workbench/test_weekly_trend.py",
    "tests/workbench/test_patterns.py",
    "tests/workbench/test_s7_pipeline.py",
    "tests/workbench/test_s8_gate.py",
    "tests/workbench/test_anti_03_replay.py",
    S8,
    ANTI_01,
    ANTI_03,
    AUTH,
)
routes(
    "workbench",
    "/api/v1/workbench",
    "GET:/improvements GET:/patterns/{pattern_id}/evidence "
    "GET:/patterns/{pattern_id}/evidence/history POST:/patterns/{pattern_id}/evidence/{card_id}",
    "tests/workbench/test_improvements.py",
    ANTI_03,
    AUTH,
)
routes(
    "evaluation",
    "/api/v1",
    """
GET:/eval/samples GET:/eval/samples/heatmap POST:/eval/samples/query POST:/eval/samples
PATCH:/eval/samples/{sample_id} POST:/eval/samples/{sample_id}/verify-repro
GET:/eval/datasets POST:/eval/datasets/freeze POST:/eval/runs GET:/eval/runs/{run_uuid}
POST:/eval/runs/{run_uuid}/cancel POST:/eval/batches GET:/eval/batches
GET:/eval/batches/{batch_run_id} GET:/eval/findings POST:/eval/findings/{finding_id}/review
""",
    "tests/evaluation/test_eval_http.py",
    "tests/evaluation/test_center.py",
    "tests/evaluation/test_preview_plan.py",
    "tests/evaluation/test_sample_concurrency.py",
    "tests/evaluation/test_finding_review.py",
    "tests/contracts/test_eval_service.py",
    "tests/contracts/test_eval_runs.py",
    ANTI_01,
    AUTH,
)
routes(
    "skills",
    "/api/v1/skills",
    """
GET: POST: GET:/resolve GET:/{skill_id} PATCH:/{skill_id} GET:/{skill_id}/bindings
POST:/{skill_id}/bindings PATCH:/{skill_id}/bindings/{binding_id}
""",
    "tests/ticket11a/test_registry.py",
    "tests/ticket11a/test_workbench_review.py",
    "tests/ticket11a/test_rework1_registry.py",
    "tests/ticket11a/test_rework2_registry.py",
    AUTH,
)

routes(
    "evaluation",
    "/api/v1",
    "GET:/dev/mock-faults POST:/dev/mock-faults",
    "tests/evaluation/test_eval_http.py",
    "tests/evaluation/test_demo_pool.py",
    CONTROLS,
    PLATFORM,
    AUTH,
    ANTI_01,
    ANTI_04,
    "tests/contracts/test_eval_service.py",
    "tests/contracts/test_eval_runs.py",
    "tests/evaluation/test_finding_review.py",
)
routes(
    "releases",
    "/api/v1/releases",
    """
GET: POST: GET:/active GET:/eligibility GET:/{release_id}
POST:/{release_id}/rollback POST:/{release_id}/resume POST:/{release_id}/manual-confirm
GET:/{release_id}/live-observation
""",
    ANTI_04,
    AUTH,
    PLATFORM,
    POLICY,
    KB_RELEASE,
    ADMISSION,
    SCOPE,
    OBSERVE,
    RECOVERY,
    LOCK_ORDER,
    SEED,
    "tests/contracts/test_eval_runs.py",
    "tests/contracts/test_kb_git.py",
)

routes(
    "workbench",
    "/api/v1/workbench",
    """
GET:/discussions/{subject_kind}/{subject_id} POST:/discussions/{subject_kind}/{subject_id}/turns
POST:/discussions/{subject_kind}/{subject_id}/turns/{turn_id}/retry
POST:/discussions/{subject_kind}/{subject_id}/decisions
""",
    "tests/workbench/test_discussions.py",
    AUTH,
)
for job in ("workbench.discussions.run", "workbench.discussions.scan"):
    RULES[WORKER, "TASK " + job] = ("tests/workbench/test_discussions.py",)
routes(
    "workbench",
    "/api/v1/workbench",
    "GET:/drafts/{turn_id} POST:/drafts/{turn_id}/apply GET:/proposals/{proposal_id}/revisions "
    "GET:/proposals/{proposal_id}/drafts",
    "tests/workbench/test_draft_review.py",
    "tests/workbench/test_draft_permissions.py",
    AUTH,
)
routes(
    "evaluation",
    "/api/v1/eval",
    "GET:/batches/{batch_run_id}/rework POST:/batches/{batch_run_id}/retry "
    "POST:/batches/{batch_run_id}/return",
    "tests/workbench/test_candidate_rework.py",
    "tests/workbench/test_candidate_return_races.py",
    AUTH,
)
for job in ("SYNC_BA_JOB", "SYNC_MR_JOB"):
    RULES[WORKER, "TASK " + job] = ("tests/collector/test_entries.py", ANTI_02)
for job in ("kb.wiki.scan", "kb.wiki.import"):
    RULES[WORKER, "TASK " + job] = ("tests/kb/test_wiki_migrations.py", ANTI_03)
for job in ("evaluation.refresh_pending", "evaluation.scan_archived"):
    RULES[WORKER, "TASK " + job] = ("tests/evaluation/test_finding_review.py", ANTI_01)
RULES[WORKER, "TASK workbench.run_weekly_pipeline"] = (
    "tests/workbench/test_s7_pipeline.py",
    "tests/ticket11a/test_consumers.py",
    "tests/workbench/test_review_scope.py",
)


# P1. Domain-wide contracts and focused test files that own each implementation.
# Use whole-file ownership for parameterized and future regressions alike.
SMOKE = (BOOT, AUTH, "tests/contracts/test_health.py")
ANTI = (ANTI_01, ANTI_02, ANTI_03, ANTI_04)
CONTRACTS = {
    "release": ("platform_a", "auth", "eval_runs", "eval_service", "kb_git", "skill_harness"),
    "collector": ("ba", "code_host", "storage"),
    "evaluation": ("eval_runs", "eval_service", "skill_harness"),
    "kb": ("kb_git", "corp_wiki", "auth"),
    "workbench": ("skill_harness", "eval_runs", "auth"),
}
OWNERS: dict[str, tuple[str, ...]] = {
    "backend/src/bwd/adapters/mock/platform_a.py": (CONTROLS, PLATFORM, ANTI_04),
    "backend/src/bwd/kernel/errors.py": ("tests/contracts/test_api_errors.py",),
}


def own(domain: str, modules: str, *files: str) -> None:
    for name in modules.split():
        folder = "" if name == "facade" else "_internal/"
        path = f"{DOMAINS}{domain}/{folder}{name}.py"
        OWNERS[path] = (*OWNERS.get(path, ()), *(f"tests/{file}.py" for file in files))


own(
    "collector", "facade ingest sync report", "collector/test_ingestion", "ticket11c/test_collector"
)
own("collector", "report", "collector/test_report")
own("collector", "adoption backfill signals", "collector/test_s2", "collector/test_backfill")
own("collector", "audit views", "collector/test_entries")
own("kb", "budget tool_types tools facade", "kb/test_tool_budget")
own("kb", "embedding reranker", "kb/test_offline_models")
own("kb", "search graph_query tools views facade", "kb/test_lifecycle_search")
own("kb", "graph_query", "ticket11c/test_graph", "workbench/test_anti_03_replay")
own("kb", "ci_validator frontmatter documents", "kb/test_admission")
own("kb", "files items indexer", "kb/test_snapshots")
own("kb", "migration_git migration_types migrations", "kb/test_wiki_migrations")
own(
    "evaluation",
    "archive findings",
    "evaluation/test_rework_access_archive",
    "ticket11c/test_collector",
)
own("evaluation", "attempts reconcile gate policy_gate replay", "ticket11c/test_snapshot")
own("evaluation", "gate policy_gate tiered", "evaluation/test_gate_matrix", "ticket11a/test_gate")
own("evaluation", "batches manifests facade", "evaluation/test_manifests")
own("evaluation", "selection tiered", "ticket11a/test_tiered", "ticket11a/test_selection_limits")
own("evaluation", "selection tiered batches manifests", "evaluation/test_preview_plan")
own("evaluation", "output_spec_validator verifiers", "workbench/test_s8_merged_checks")
own("workbench", "attribution facts", "workbench/test_attribution")
own("workbench", "improvements evidence_types evidence_records", "workbench/test_improvements")
own("workbench", "patterns lifecycle", "workbench/test_patterns")
own("workbench", "patterns registry facade weekly views", "workbench/test_weekly_trend")
own("workbench", "registry skill_scope", "ticket11a/test_registry")
own("workbench", "registry s8_offline s8_runner proposals", "ticket11a/test_workbench_review")
own(
    "workbench",
    "facade weekly efficiency views",
    "workbench/test_weekly",
    "ticket11c/test_operations",
)
own("workbench", "facade s7 proposals proposal_scope proposal_types", "workbench/test_s7_pipeline")
own("workbench", "s8_checks s8_runner s8_offline", "workbench/test_s8_checks")
own("workbench", "s8_checks", "workbench/test_s8_merged_checks")
own("workbench", "policy_migrations", "workbench/test_round1_migrations")

own(
    "release",
    "facade types activation records",
    "integration/test_anti_04",
    "release/test_recovery",
    "release/test_policy",
)
own("release", "facade policy", "release/test_policy", "release/test_release_seed")
own("release", "facade kb_guard", "release/test_kb_release", "kb/test_lifecycle_search")
own("release", "facade observation", "release/test_observation")
own("evaluation", "facade tiered", "release/test_policy")
own("workbench", "facade lifecycle", "release/test_recovery")

own("release", "facade types activation records policy", "release/test_release_admission")
own("release", "facade types records visibility kb_guard", "release/test_release_scope")
own("evaluation", "facade tiered", "release/test_release_admission")
own("workbench", "facade lifecycle proposals s8_offline", "release/test_release_admission")
own("workbench", "facade proposal_scope", "release/test_release_scope")
own("kb", "facade graph_query migrations migration_git", "release/test_release_scope")

own("release", "facade activation records policy", "release/test_release_lock_order")
own("workbench", "facade facts lifecycle proposals s8_runner", "release/test_release_lock_order")
own("kb", "facade indexer", "release/test_release_lock_order")

own(
    "workbench",
    "discussion_material discussion_reviews discussion_runner discussion_types discussions",
    "workbench/test_discussions",
)
own("workbench", "s7_reservation s7_submission", "workbench/test_s7_pipeline")
own(
    "workbench",
    "draft_anchor draft_review draft_comparison revision_store "
    "revision_types source_grants proposals",
    "workbench/test_draft_review",
)
own("kb", "items facade", "workbench/test_discussions", "workbench/test_discussion_sources")
own("kb", "items facade", "workbench/test_draft_permissions")
own(
    "workbench",
    "source_grants draft_review proposal_scope discussion_history",
    "workbench/test_draft_permissions",
)
own(
    "workbench",
    "draft_anchor draft_review revision_store s7_submission discussions",
    "workbench/test_draft_binding",
)
own(
    "workbench",
    "discussion_material discussions discussion_runner",
    "workbench/test_discussion_sources",
)

own("workbench", "candidate_returns rework_types proposals", "workbench/test_candidate_rework")
own("evaluation", "rework batches reconcile", "workbench/test_candidate_rework")

own(
    "workbench", "candidate_returns rework_types proposals", "workbench/test_candidate_return_races"
)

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
ANTI_03 = "tests/integration/test_anti_03.py"
AUTH = "tests/contracts/test_auth.py"
BOOT = "tests/contracts/test_bootstrap.py"
S8 = "tests/workbench/test_s8_merged_checks.py"
RULES: Rules = {
    (APPS + "bootstrap.py", "DI ports"): (BOOT, AUTH),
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
    "tests/contracts/test_kb_git.py",
    ANTI_03,
    AUTH,
)
routes(
    "kb_tools",
    "/api/v1/kb",
    """
POST:/tools/ls POST:/tools/grep POST:/tools/read POST:/tools/search POST:/tools/wiki_search
POST:/search
""",
    "tests/kb/test_tool_budget.py",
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
POST:/wiki-migrations/{migration_id}/decision
""",
    "tests/kb/test_wiki_migrations.py",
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
    "evaluation",
    "/api/v1",
    """
GET:/eval/samples GET:/eval/samples/heatmap POST:/eval/samples/query POST:/eval/samples
PATCH:/eval/samples/{sample_id} POST:/eval/samples/{sample_id}/verify-repro
POST:/eval/datasets/freeze POST:/eval/runs GET:/eval/runs/{run_uuid}
POST:/eval/runs/{run_uuid}/cancel POST:/eval/batches GET:/eval/batches
GET:/eval/batches/{batch_run_id} GET:/eval/findings POST:/eval/findings/{finding_id}/review
GET:/dev/mock-faults POST:/dev/mock-faults
""",
    "tests/evaluation/test_eval_http.py",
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
    "tests/ticket11a/test_rework1_registry.py",
    "tests/ticket11a/test_rework2_registry.py",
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
ANTI = (ANTI_01, ANTI_02, ANTI_03)
CONTRACTS = {
    "collector": ("ba", "code_host", "storage"),
    "evaluation": ("eval_runs", "eval_service", "skill_harness"),
    "kb": ("kb_git", "corp_wiki", "auth"),
    "workbench": ("skill_harness", "eval_runs", "auth"),
}
OWNERS: dict[str, tuple[str, ...]] = {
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
own("evaluation", "output_spec_validator verifiers", "workbench/test_s8_merged_checks")
own("workbench", "attribution facts", "workbench/test_attribution")
own("workbench", "patterns lifecycle", "workbench/test_patterns")
own("workbench", "registry skill_scope", "ticket11a/test_registry")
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

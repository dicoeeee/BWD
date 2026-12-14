"""Duration estimates affect placement only. Each bin becomes one pytest session."""

import json
import math
from collections import defaultdict
from pathlib import Path

from .protocol import exact

DEMO = "tests/test_demo_seed.py::test_"
SEEDS = {
    DEMO + "repeat_seed_and_reset_touch_only_managed_main": 74.26,
    DEMO + "sync_after_seed_uses_ba_even_at_identical_timestamp": 91.25,
    DEMO + "seed_after_ba_reconciles_adoption_and_preserves_task_fields": 64.59,
}


# Rounded per-node seconds from 11d's full 11c checkout run, including setup and
# teardown. Keep only files whose total differs from the 0.15s/node fallback by
# at least 3s, plus a starting estimate for the new subprocess tests.
INITIAL = {
    "tests/collector/test_backfill.py": 0.47,
    "tests/collector/test_ingestion.py": 0.66,
    "tests/collector/test_report.py": 0.01,
    "tests/collector/test_s2.py": 0.02,
    "tests/contracts/test_agent_runtime.py": 0.57,
    "tests/db/test_constraints.py": 0.01,
    "tests/evaluation/test_batch_replay_json.py": 6.13,
    "tests/evaluation/test_candidate_package.py": 6.21,
    "tests/evaluation/test_demo_pool.py": 26.01,
    "tests/evaluation/test_eval_http.py": 4.34,
    "tests/evaluation/test_eval_shared_reads.py": 4.2,
    "tests/evaluation/test_frozen_run_entry.py": 3.99,
    "tests/evaluation/test_history_upgrade.py": 5.5,
    "tests/evaluation/test_legacy_repro_admission.py": 5.12,
    "tests/evaluation/test_manifests.py": 1.0,
    "tests/evaluation/test_migration_capacity.py": 4.96,
    "tests/evaluation/test_rework_cost_wiki_seed.py": 3.27,
    "tests/integration/test_anti_01.py": 0.4,
    "tests/kb/test_admission.py": 0.57,
    "tests/kb/test_composition.py": 2.6,
    "tests/kb/test_http.py": 2.03,
    "tests/kb/test_seed_baseline.py": 30.27,
    "tests/kb/test_seeded_tool_smoke.py": 16.27,
    "tests/kb/test_snapshots.py": 1.16,
    "tests/kb/test_tool_budget.py": 0.88,
    "tests/kb/test_wiki_migrations.py": 1.67,
    "tests/kernel/test_digests.py": 0.01,
    "tests/parallel_runner/test_process.py": 1.0,
    "tests/runtime/test_databases.py": 1.32,
    "tests/test_demo_seed.py": 3.42,
    "tests/test_multi_skill_seed.py": 7.6,
    "tests/test_rework1_seed.py": 10.09,
    "tests/test_rework2_patterns.py": 9.47,
    "tests/test_rework3_draft.py": 24.41,
    "tests/test_worker_logging.py": 7.47,
    "tests/ticket11a/test_gate.py": 1.2,
    "tests/ticket11a/test_registry.py": 0.92,
    "tests/ticket11a/test_rework1_evidence.py": 1.3,
    "tests/ticket11a/test_rework1_registry.py": 1.82,
    "tests/ticket11a/test_rework2_registry.py": 0.64,
    "tests/ticket11a/test_rework2_replay.py": 4.71,
    "tests/ticket11a/test_seed.py": 34.85,
    "tests/ticket11a/test_selection_limits.py": 1.35,
    "tests/ticket11a/test_tiered.py": 2.91,
    "tests/ticket11a/test_workbench_scopes.py": 1.28,
    "tests/ticket11b/test_e2e_multi_skill_chain.py": 20.0,
    "tests/ticket11b/test_e2e_skill_variants.py": 3.46,
    "tests/ticket11b/test_rework1.py": 6.49,
    "tests/ticket11b/test_rework2.py": 7.43,
    "tests/ticket11c/test_collector.py": 0.44,
    "tests/ticket11c/test_graph.py": 1.07,
    "tests/ticket11c/test_operations.py": 0.35,
    "tests/ticket11c/test_snapshot.py": 0.46,
    "tests/workbench/test_patterns.py": 0.4,
    "tests/workbench/test_rework_cohorts.py": 0.66,
    "tests/workbench/test_rework_seed.py": 31.74,
    "tests/workbench/test_round1_inputs.py": 3.8,
    "tests/workbench/test_round1_migrations.py": 3.61,
    "tests/workbench/test_round1_patterns.py": 2.72,
    "tests/workbench/test_round1_receipts.py": 3.5,
    "tests/workbench/test_round2_cache.py": 4.51,
    "tests/workbench/test_round2_families.py": 5.42,
    "tests/workbench/test_round2_skill_profile.py": 0.97,
    "tests/workbench/test_round3_observation.py": 7.56,
    "tests/workbench/test_round3_skill_risk.py": 3.84,
    "tests/workbench/test_round4_closed_loop.py": 5.73,
    "tests/workbench/test_s7_pipeline.py": 5.77,
    "tests/workbench/test_s8_gate.py": 8.07,
    "tests/workbench/test_s8_merged_checks.py": 5.36,
    "tests/workbench/test_s8_registry_engine.py": 2.81,
    "tests/workbench/test_s8_review.py": 8.93,
    "tests/workbench/test_s8_review_closure.py": 4.02,
    "tests/workbench/test_weekly.py": 0.98
}


def worker_count(raw: str) -> int:
    if not raw.isascii() or not raw.isdecimal() or int(raw) < 1:
        raise ValueError("TEST_WORKERS must be a positive integer")
    return int(raw)


def read_weights(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_bytes())
        if isinstance(data, dict):
            return {
                key: float(value)
                for key, value in data.items()
                if type(value) in (float, int) and math.isfinite(value) and value > 0
            }
    except (OSError, ValueError, OverflowError, RecursionError):
        pass
    return {}


def unit(node: str) -> str:
    return node if node in SEEDS else node.partition("::")[0]


def plan(ids: list[str], weights: dict[str, float], count: int) -> list[list[str]]:
    exact(ids, ids, "discovery")
    groups: dict[str, list[str]] = defaultdict(list)
    for node in ids:
        groups[unit(node)].append(node)
    costs = {
        key: sum(weights.get(n, SEEDS.get(key, INITIAL.get(key, 0.15))) for n in nodes)
        for key, nodes in groups.items()
    }
    bins: list[list[str]] = [[] for _ in range(min(count, len(groups)))]
    loads = [0.0] * len(bins)
    for key in sorted(groups, key=lambda k: (-costs[k], k)):
        i = min(range(len(bins)), key=loads.__getitem__)
        bins[i].extend(groups[key])
        loads[i] += costs[key]
    exact(ids, [node for batch in bins for node in batch], "plan")
    return bins

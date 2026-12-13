"""Exercise the Stage 1/2a boundary with two independent PostgreSQL databases."""

from uuid import uuid4

import pytest
from eval_fixtures import REVIEWER

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.domains.evaluation.facade import BatchSubmit, Evaluation
from bwd.kernel.db import Base
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.kernel.models.kb import KbSnapshot
from bwd.kernel.models.skills import Skill, SkillBinding
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSampleUpsertRequest,
)


@pytest.fixture
def databases(db_factory):
    with db_factory() as public, db_factory() as legacy:
        for table in (Skill, SkillBinding, EvalBatchManifest, EvalFakeFixFinding, KbSnapshot):
            table.__table__.create(public)
        with public.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO skills "
                "(skill_id,display_name,platform_a_name,git_repo_id,skill_dir, "
                "eval_dir,sealed_evidence_path,supported_entry_scenarios) "
                "VALUES "
                "('ci-self-healing','CI','CI','r','skill','eval','eval/sealed',"
                "ARRAY['mr_pipeline','local_compile','local_log_download'])"
            )
            conn.exec_driver_sql(
                "INSERT INTO skill_bindings (binding_id,skill_id,scope_level,entry_scenario) "
                "SELECT e,skill_id,'global',e FROM skills,unnest(supported_entry_scenarios) e"
            )
        with legacy.begin() as conn:
            conn.exec_driver_sql("CREATE SCHEMA legacy_eval")
            tables = [t for t in Base.metadata.tables.values() if t.schema == "legacy_eval"]
            Base.metadata.create_all(conn, tables=tables)
        yield public, legacy


@pytest.fixture
def setup(databases, tmp_path, storage):
    public, legacy = databases
    fixture = ROOT / "fixtures/mini_skill_repo"
    service = EvalServiceMock(
        legacy,
        storage,
        fixture,
        tmp_path,
        4,
        cross_scenario_tag="cross",
        candidate_repos={"mini_skill_repo"},
    )
    return Evaluation(public, service, "cross", storage=storage), service


def sample(service, key, **fields):
    defaults = {
        "sample_id": key,
        "lineage_id": key,
        "product_id": "alpha",
        "language": "java",
        "build_tool": "maven",
        "eval_category_code": "dependency",
        "difficulty": "easy",
        "entry_scenario": "mr_pipeline",
        "skill_runtime_context": "inline_ci_job",
        "expected_disposition": "must_fix",
        "expected_route": "standard_flow",
        "problem_input_uri": "s3://inputs/java",
        "scoring_spec_json": {},
        "status": "active",
    }
    return service.upsert_sample(
        EvalSampleUpsertRequest.model_validate(defaults | fields), actor=REVIEWER
    )


def submission(service, ids, **fields):
    release = service.freeze_dataset_release(
        DatasetFreezeRequest(dataset_version=uuid4().hex, sample_ids=ids)
    )
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo")
    skill = {"generic_skill_sha256": "1" * 64, "enterprise_bundle_sha256": digest}
    defaults = {
        "batch_run_id": uuid4().hex,
        "dataset_version": release.dataset_version,
        "dataset_manifest_sha256": release.manifest_sha256,
        "optimization_goal": "effectiveness",
        "baseline_skill_ref": skill,
        "candidate_skill_ref": skill,
        "gate_rule_version": "v1",
        "baseline_snapshot_id": "baseline",
        "candidate_snapshot_id": "candidate",
        "s8b_receipt_id": "rcpt",
        "s8b_passed": True,
        "s8b_generic_skill_sha256": "1" * 64,
        "s8b_enterprise_bundle_sha256": digest,
    }
    return BatchSubmit.model_validate(defaults | fields)

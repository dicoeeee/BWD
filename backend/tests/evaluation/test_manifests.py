"""Exercise the Stage 1/2a boundary with two independent PostgreSQL databases."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.domains.evaluation.facade import BatchSubmit, Evaluation, PreviewRequest
from bwd.kernel.db import Base
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.kernel.models.kb import KbSnapshot
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSampleUpsertRequest,
    SampleTagQueryRequest,
)


@pytest.fixture(scope="module")
def databases(db_factory):
    with db_factory() as public, db_factory() as legacy:
        for table in (EvalBatchManifest, EvalFakeFixFinding, KbSnapshot):
            table.__table__.create(public)
        with legacy.begin() as conn:
            conn.exec_driver_sql("CREATE SCHEMA legacy_eval")
            tables = [t for t in Base.metadata.tables.values() if t.schema == "legacy_eval"]
            Base.metadata.create_all(conn, tables=tables)
        yield public, legacy


@pytest.fixture
def setup(databases, tmp_path, storage):
    public, legacy = databases
    fixture = ROOT / "fixtures/mini_skill_repo"
    service = EvalServiceMock(legacy, storage, fixture, tmp_path, 4, cross_scenario_tag="cross")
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
    return service.upsert_sample(EvalSampleUpsertRequest.model_validate(defaults | fields))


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


def test_full_mustpass_cross_scenario_and_preview_capacity(setup):
    domain, service = setup
    prefix = uuid4().hex
    java, must, cross, other = [f"{prefix}-{name}" for name in ("java", "must", "cross", "other")]
    sample(service, java, is_must_pass=True, custom_tags=["cross"])
    sample(service, must, language="python", is_must_pass=True)
    sample(service, cross, language="go", custom_tags=["cross"], entry_scenario="local_compile")
    sample(service, other, language="cpp")
    request = submission(
        service,
        [java, must, cross, other],
        rules=[
            {"filters": {"language": "java"}, "repeats": 3},
            {"filters": {"sample_id": java}, "repeats": 2},
        ],
    )
    query = PreviewRequest(dataset_version=request.dataset_version, rules=request.rules)
    plain = domain.preview(query)
    assert (plain.paired_runs, plain.total_executions, plain.estimated_container_hours) == (
        3,
        6,
        2.5,
    )
    preview = domain.preview(query.model_copy(update={"is_standard_release": True}))
    direct = service.query_samples(
        SampleTagQueryRequest(
            dataset_version=request.dataset_version, rules=request.rules, is_standard_release=True
        )
    )
    assert direct == preview
    manifest = domain.create_batch(request)
    expected = {java: 3, must: 1, cross: 1}
    assert {s.sample_id: s.repeats for s in preview.deduped_samples} == expected
    assert {s.sample_id: s.repeats for s in manifest.frozen_samples} == expected
    assert all(
        s.baseline_sample_version == s.candidate_sample_version == 1
        for s in manifest.frozen_samples
    )
    assert manifest.paired_runs == preview.paired_runs == 5
    assert manifest.total_executions == preview.total_executions == 10
    assert manifest.estimated_container_hours == preview.estimated_container_hours
    assert manifest.p95_estimation_basis == preview.p95_estimation_basis == "heuristic_from_avg"
    assert manifest.estimated_p95_minutes == preview.estimated_p95_minutes
    assert manifest.available_concurrency == preview.available_concurrency == 4
    assert manifest.s8b_receipt_id == request.s8b_receipt_id and manifest.s8b_passed
    assert manifest in domain.list_batches()
    detail = domain.get_batch(request.batch_run_id)
    assert len(detail.runs) == 10
    for run in detail.runs:
        assert run.actual_sample_version == 1
        assert (
            run.actual_enterprise_bundle_sha256
            == request.baseline_skill_ref.enterprise_bundle_sha256
        )
        assert run.duration_sec and run.token_usage.input_tokens > 0
        assert run.host_receipt.receipt_schema_version == "1.0"
        assert run.actual_case_sources[0]["snapshot_id"] == run.arm


def test_mid_dispatch_replays_committed_manifest_not_current_rules(
    setup, databases, monkeypatch, storage
):
    domain, service = setup
    public, legacy = databases
    sample_id = uuid4().hex
    sample(service, sample_id)
    request = submission(service, [sample_id], rules=[{"repeats": 2}])
    trigger = service.trigger_run
    dispatched = []

    def lost_ack(run):
        with Session(public) as db:
            assert db.get(EvalBatchManifest, request.batch_run_id).total_executions == 4
        response = trigger(run)
        dispatched.append(response)
        if len(dispatched) == 2:
            raise InterruptedError("lost acknowledgement")
        return response

    monkeypatch.setattr(service, "trigger_run", lost_ack)
    with pytest.raises(InterruptedError):
        domain.create_batch(request)
    assert len(service.list_batch_runs(request.batch_run_id)) == 2
    sample(service, sample_id, language="go")

    frozen_query = service.query_samples

    def read_gate_members(query):
        # The gate independently checks the frozen MustPass roster after dispatch.
        # Dispatch itself must never reselect the submitted repeat/tag rules.
        assert query == SampleTagQueryRequest(dataset_version=request.dataset_version)
        return frozen_query(query)

    monkeypatch.setattr(service, "query_samples", read_gate_members)
    restarted = Evaluation(public, service, "different-config-after-restart", storage=storage)
    replayed = restarted.create_batch(request)
    assert set(dispatched[:2]).issubset(dispatched[2:])
    assert len(service.list_batch_runs(request.batch_run_id)) == replayed.total_executions == 4
    with Session(legacy) as db:
        assert (
            db.scalar(
                select(func.count()).where(
                    EvalRun.batch_run_id == request.batch_run_id, EvalRun.actual_sample_version == 1
                )
            )
            == 4
        )
    with pytest.raises(ConflictError):
        restarted.create_batch(request.model_copy(update={"gate_rule_version": "v2"}))
    assert len(dispatched) == 6


def test_concurrent_submissions_claim_one_manifest_and_one_trial_per_arm(setup):
    domain, service = setup
    sample_id = uuid4().hex
    sample(service, sample_id)
    request = submission(service, [sample_id])
    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.map(domain.create_batch, [request, request])
    assert first == second
    assert len(service.list_batch_runs(first.batch_run_id)) == 2


@pytest.mark.parametrize(
    ("prior", "policy_changed"),
    [
        ({"expected_disposition": "must_handoff_or_ban", "expected_route": "policy_ban"}, True),
        ({"expected_disposition": "must_handoff_or_ban"}, True),
        ({"expected_route": "case_lookup_only"}, True),
        ({"language": "go", "custom_tags": ["reviewed"]}, False),
    ],
    ids=["route-and-disposition", "disposition-only", "route-only", "tags-only"],
)
def test_migrated_pair_pins_both_versions_and_rejects_wrong_bindings(setup, prior, policy_changed):
    domain, service = setup
    sample_id = uuid4().hex
    sample(service, sample_id, **prior)
    sample(service, sample_id)
    mapping = {
        "sample_id": sample_id,
        "baseline_sample_version": 1,
        "candidate_sample_version": 2,
        "confirmed": True,
    }
    request = submission(service, [sample_id], rules=[{"repeats": 3}], policy_migrations=[mapping])
    sample(service, sample_id, language="go")
    query = PreviewRequest(
        dataset_version=request.dataset_version,
        rules=request.rules,
        policy_migrations=request.policy_migrations,
        is_standard_release=True,
    )
    if not policy_changed:
        with pytest.raises(ConflictError, match="policy change"):
            domain.preview(query)
        with pytest.raises(ConflictError, match="policy change"):
            domain.create_batch(request)
        assert service.list_batch_runs(request.batch_run_id) == []
        with pytest.raises(NotFoundError):
            domain.get_batch(request.batch_run_id)
        ordinary = domain.create_batch(request.model_copy(update={"policy_migrations": ()}))
        assert (
            ordinary.paired_runs
            == domain.preview(query.model_copy(update={"policy_migrations": ()})).paired_runs
            == 3
        )
        return
    preview = domain.preview(query)
    manifest = domain.create_batch(request)
    (pair,) = manifest.frozen_samples
    assert manifest.paired_runs == preview.paired_runs == pair.repeats == 1
    assert (
        pair.is_policy_migrated,
        pair.baseline_sample_version,
        pair.candidate_sample_version,
    ) == (True, 1, 2)
    assert {
        r.arm: r.actual_sample_version for r in service.list_batch_runs(manifest.batch_run_id)
    } == {"baseline": 1, "candidate": 2}

    for patch, error in [
        ({"candidate_sample_version": 3}, ConflictError),
        ({"confirmed": False}, ValidationError),
        ({"baseline_sample_version": 1, "sample_id": "missing"}, ConflictError),
    ]:
        fields = request.model_dump(mode="json") | {
            "batch_run_id": uuid4().hex,
            "policy_migrations": [mapping | patch],
        }
        with pytest.raises(error):
            domain.create_batch(BatchSubmit.model_validate(fields))
        with pytest.raises(NotFoundError):
            domain.get_batch(fields["batch_run_id"])


def test_invalid_release_prevents_any_dispatch_or_manifest(setup):
    domain, service = setup
    sample_id = uuid4().hex
    sample(service, sample_id)
    request = submission(service, [sample_id], dataset_manifest_sha256="0" * 64)
    with pytest.raises(ConflictError):
        domain.create_batch(request)
    assert service.list_batch_runs(request.batch_run_id) == []
    with pytest.raises(NotFoundError):
        domain.get_batch(request.batch_run_id)


def test_missing_baseline_version_and_incomplete_s8b_rejected_before_freeze(setup, monkeypatch):
    domain, service = setup
    key = uuid4().hex
    sample(service, key, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    sample(service, key)
    request = submission(
        service,
        [key],
        policy_migrations=[
            {
                "sample_id": key,
                "baseline_sample_version": 1,
                "candidate_sample_version": 2,
                "confirmed": True,
            }
        ],
    )

    def missing_version(sample_id, version):
        assert (sample_id, version) == (key, 1)
        raise NotFoundError("No historical version")

    monkeypatch.setattr(service, "get_sample_version", missing_version)
    with pytest.raises(NotFoundError):
        domain.create_batch(request)
    with pytest.raises(NotFoundError):
        domain.get_batch(request.batch_run_id)
    assert service.list_batch_runs(request.batch_run_id) == []
    for evidence in [
        {"s8b_receipt_id": None},
        {"s8b_passed": False, "s8b_enterprise_bundle_sha256": None},
        dict(s8b_receipt_id=None, s8b_enterprise_bundle_sha256=None, s8b_generic_skill_sha256=None),
    ]:
        with pytest.raises(ValidationError):
            BatchSubmit.model_validate(request.model_dump(mode="json") | evidence)


def test_historical_manifest_stays_readable_without_dispatch_fields(setup, databases):
    domain, _ = setup
    public, _ = databases
    key = uuid4().hex
    with Session(public) as db, db.begin():
        db.add(
            EvalBatchManifest(
                batch_run_id=key,
                dataset_version="legacy-v1",
                dataset_manifest_sha256="historical",
                optimization_goal="efficiency",
                baseline_skill_ref={"version": "1"},
                candidate_skill_ref={"version": "2"},
                gate_rule_version="v1",
                tag_query_rules=[],
                frozen_samples=[
                    {
                        "sample_id": "old",
                        "baseline_sample_version": 1,
                        "candidate_sample_version": 1,
                        "is_policy_migrated": False,
                        "is_must_pass": True,
                        "repeats": 1,
                    }
                ],
                paired_runs=1,
                total_executions=2,
                estimated_container_hours=1,
                estimated_p95_minutes=60,
                available_concurrency=2,
            )
        )
    detail = domain.get_batch(key)
    assert detail.candidate_skill_ref["version"] == "2"
    assert detail.frozen_samples[0].product_id is None
    assert detail.runs == ()

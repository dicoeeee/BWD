"""A new release must audit the selected head even when legacy rows lost their origin."""

from datetime import UTC, datetime

import pytest
from eval_fixtures import REVIEWER, sample
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import DatasetFreezeRequest


@pytest.mark.parametrize(
    ("sample_ids", "stale_timestamp"),
    [(None, False), (("ordinary", "production"), True)],
    ids=["all-active-without-verification", "explicit-mixed-list-with-invalid-old-verification"],
)
def test_freeze_checks_recovered_production_source_before_writing(
    engine, storage, tmp_path, sample_ids, stale_timestamp
):
    service = EvalServiceMock(engine, storage, ROOT / "fixtures/mini_skill_repo", tmp_path, 4)
    service.upsert_sample(sample("ordinary", status="active"), actor=REVIEWER)
    source = sample("production", source_task_id="build-task")
    service.upsert_sample(source, actor=REVIEWER)
    assert service.verify_sample_repro("production", 1).verified
    new_meta = source.repro_env_meta
    if stale_timestamp:
        new_meta = new_meta.model_copy(update={"expected_failure_fingerprint": "other-error"})
    version = service.upsert_sample(
        source.model_copy(update={"language": "cpp", "repro_env_meta": new_meta}), actor=REVIEWER
    )
    # Old writers could lose provenance and mark the replacement version active.
    with Session(engine) as db, db.begin():
        owner = db.get_one(EvalSample, "production")
        row = db.get_one(EvalSampleVersion, ("production", version.sample_version))
        owner.status = "active"
        owner.source_task_id = None
        owner.repro_verified_at = datetime.now(UTC) if stale_timestamp else None
        row.tags_snapshot = {**row.tags_snapshot, "source_task_id": None}

    selected = DatasetFreezeRequest(dataset_version="selected", sample_ids=sample_ids)
    with pytest.raises(ConflictError, match="repro"):
        service.freeze_dataset_release(selected)
    with pytest.raises(NotFoundError):
        service.get_dataset_release("selected")

    # An explicit subset containing only a legitimate member still freezes.
    control = DatasetFreezeRequest(dataset_version="ordinary-only", sample_ids=["ordinary"])
    assert service.freeze_dataset_release(control).sample_manifest[0].sample_id == "ordinary"

    if stale_timestamp:
        assert not service.verify_sample_repro("production", version.sample_version).verified
        version = service.upsert_sample(source, actor=REVIEWER)
    assert service.verify_sample_repro("production", version.sample_version).verified
    release = service.freeze_dataset_release(selected)
    assert {(m.sample_id, m.sample_version) for m in release.sample_manifest} == {
        ("ordinary", 1),
        ("production", version.sample_version),
    }

    # Replaying a release with identical membership is independent of today's input availability.
    storage.objects.clear()
    assert service.freeze_dataset_release(selected) == release
    assert service.get_dataset_release("selected") == release


def test_full_freeze_rejects_active_member_with_missing_current_version(engine, storage, tmp_path):
    service = EvalServiceMock(engine, storage, ROOT / "fixtures/mini_skill_repo", tmp_path, 4)
    service.upsert_sample(sample("valid", status="active"), actor=REVIEWER)
    service.upsert_sample(sample("broken", status="active"), actor=REVIEWER)
    with Session(engine) as db, db.begin():
        db.get_one(EvalSample, "broken").current_version = 2

    with pytest.raises(ConflictError, match="no current sample version"):
        service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="all"))
    with pytest.raises(NotFoundError):
        service.get_dataset_release("all")

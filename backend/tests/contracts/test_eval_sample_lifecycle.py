"""Sample governance regressions against the legacy writer and a real object bucket."""

from urllib.parse import urlsplit

import pytest
from eval_fixtures import REVIEWER, active, restore_legacy_head, sample

from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.ports.eval_service import DatasetFreezeRequest, EvalSamplePatchRequest


@pytest.mark.parametrize("status", ["excluded", "suspect_defect"])
def test_missing_frozen_input_allows_status_only_cleanup(
    eval_api, storage, key, status, monkeypatch
):
    original = active(eval_api, key, source_task_id="production")
    frozen = eval_api.freeze_dataset_release(
        DatasetFreezeRequest(dataset_version=key, sample_ids=[key])
    )
    storage.client.remove_object(
        storage.bucket, urlsplit(original.problem_input_uri).path.lstrip("/")
    )
    assert not storage.exists(original.problem_input_uri)
    get = type(storage).get_bytes
    reads = []

    def observe_read(store, uri):
        reads.append(uri)
        return get(store, uri)

    monkeypatch.setattr(type(storage), "get_bytes", observe_read)
    for _ in range(2):
        result = eval_api.patch_sample(key, EvalSamplePatchRequest(status=status), actor=REVIEWER)
        assert result.sample_version == original.sample_version and result.status == status
        assert result.content_sha256 == original.content_sha256
    assert not reads
    assert eval_api.get_dataset_release(key) == frozen
    with pytest.raises(NotFoundError):
        eval_api.patch_sample(
            key, EvalSamplePatchRequest(status=status, language="go"), actor=REVIEWER
        )


def test_full_upsert_can_only_bypass_missing_input_for_the_same_content(eval_api, storage, key):
    original = active(eval_api, key)
    uri = original.problem_input_uri
    storage.client.remove_object(storage.bucket, urlsplit(uri).path.lstrip("/"))
    excluded = eval_api.upsert_sample(
        sample(key, problem_input_uri=uri, status="excluded"), actor=REVIEWER
    )
    assert excluded.sample_version == original.sample_version
    assert excluded.content_sha256 == original.content_sha256
    with pytest.raises(NotFoundError):
        eval_api.upsert_sample(
            sample(key, problem_input_uri=uri, language="go", status="excluded"), actor=REVIEWER
        )


def test_patch_inherits_early_production_source_and_downgrades_new_version(eval_api, eval_db, key):
    active(eval_api, key, source_task_id="origin")
    v2 = active(eval_api, key, source_task_id="origin", language="cpp")
    restore_legacy_head(eval_db, v2, source_task_id=None)
    with pytest.raises(ConflictError):
        eval_api.patch_sample(
            key, EvalSamplePatchRequest(status="active", difficulty="hard"), actor=REVIEWER
        )
    v3 = eval_api.patch_sample(
        key, EvalSamplePatchRequest(source_task_id=None, difficulty="hard"), actor=REVIEWER
    )
    assert (v3.sample_version, v3.source_task_id, v3.status) == (3, "origin", "draft_unverified")
    assert eval_api.verify_sample_repro(key, 3).verified
    assert eval_api.get_sample_version(key, 1).source_task_id == "origin"


def test_upsert_checks_early_source_on_legacy_head(eval_api, eval_db, key):
    active(eval_api, key, source_task_id="origin")
    v2 = active(eval_api, key, source_task_id="origin", language="cpp")
    restore_legacy_head(eval_db, v2, source_task_id=None)
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, source_task_id="replacement"), actor=REVIEWER)
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, status="active", language="go"), actor=REVIEWER)
    v3 = eval_api.upsert_sample(sample(key, language="go"), actor=REVIEWER)
    assert (v3.sample_version, v3.source_task_id, v3.status) == (3, "origin", "draft_unverified")


@pytest.mark.parametrize("split", ["dev", "holdout"])
def test_new_version_of_legacy_split_sample_is_regression(eval_api, eval_db, key, split):
    original = active(eval_api, key)
    restore_legacy_head(eval_db, original, split=split)
    cleaned = eval_api.patch_sample(
        key, EvalSamplePatchRequest(status="suspect_defect"), actor=REVIEWER
    )
    assert (cleaned.sample_version, cleaned.split) == (1, split)
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, split=split, language="go"), actor=REVIEWER)
    with pytest.raises(ConflictError):
        eval_api.patch_sample(
            key, EvalSamplePatchRequest(split=split, language="go"), actor=REVIEWER
        )
    updated = eval_api.patch_sample(key, EvalSamplePatchRequest(language="go"), actor=REVIEWER)
    assert (updated.sample_version, updated.split, updated.status) == (
        2,
        "regression",
        "suspect_defect",
    )
    assert eval_api.get_sample_version(key, 1).split == split


def test_recovering_source_on_an_old_split_writes_a_regression_version(eval_api, eval_db, key):
    active(eval_api, key, source_task_id="origin")
    prior = active(eval_api, key, source_task_id="origin", language="cpp")
    restore_legacy_head(eval_db, prior, source_task_id=None, split="holdout")
    edited = eval_api.patch_sample(key, EvalSamplePatchRequest(source_task_id=None), actor=REVIEWER)
    assert (edited.source_task_id, edited.split, edited.status) == (
        "origin",
        "regression",
        "draft_unverified",
    )
    assert edited.sample_version == prior.sample_version + 1

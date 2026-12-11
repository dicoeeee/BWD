"""HTTP readback of production provenance repaired on a legacy sample head."""

import pytest
from eval_fixtures import restore_legacy_head, sample
from sqlalchemy.orm import Session

from bwd.kernel.models.legacy_eval import EvalSampleVersion
from bwd.ports.eval_service import EvalSampleVersionRecord

API = "/api/v1/eval"


@pytest.mark.parametrize("status", ["excluded", "suspect_defect"])
def test_status_patch_and_lists_share_recovered_source(eval_client, engine, status):
    key = "production"
    from workbench_fixtures import task

    with Session(engine) as db, db.begin():
        task(db, "original-task")
    original = sample(key, source_task_id="original-task")
    assert eval_client.post(f"{API}/samples", json=original.model_dump(mode="json")).is_success
    changed = eval_client.patch(f"{API}/samples/{key}", json={"language": "cpp"})
    version = EvalSampleVersionRecord.model_validate(changed.json())
    assert version.sample_version == 2
    verify = eval_client.post(f"{API}/samples/{key}/verify-repro", json={"sample_version": 2})
    assert verify.json()["verified"]
    restore_legacy_head(engine, version, source_task_id=None)
    independent = sample("unrelated", status="active")
    assert eval_client.post(f"{API}/samples", json=independent.model_dump(mode="json")).is_success
    release = eval_client.post(f"{API}/datasets/freeze", json={"dataset_version": "ds"})
    assert release.is_success, release.text
    with Session(engine) as db:
        old = db.get_one(EvalSampleVersion, (key, 2))
        assert old.tags_snapshot["source_task_id"] is None
        digest = old.content_sha256

    patch = eval_client.patch(f"{API}/samples/{key}", json={"status": status})
    assert patch.is_success and patch.json()["source_task_id"] == "original-task"
    listed = eval_client.get(f"{API}/samples", params={"status": status})
    assert listed.json() == [patch.json()]
    frozen = eval_client.post(f"{API}/samples/query", json={"dataset_version": "ds"})
    assert {s["sample_id"]: s["source_task_id"] for s in frozen.json()["deduped_samples"]} == {
        key: "original-task",
        "unrelated": None,
    }
    with Session(engine) as db:
        old = db.get_one(EvalSampleVersion, (key, 2))
        assert old.tags_snapshot["source_task_id"] is None
        assert old.content_sha256 == digest == patch.json()["content_sha256"]

"""Production sample admission, immutable inputs and frozen tag selection."""

import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest
from eval_fixtures import active, batch, sample
from pydantic import ValidationError

from bwd.kernel.errors import ConflictError
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSamplePatchRequest,
    SampleTagQueryRequest,
)


def test_production_edit_inherits_source_and_requires_fresh_reproduction(eval_api, key):
    first = active(eval_api, key, source_task_id="prod-task")
    changes = {"scoring_spec_json": {"prompt": "changed diagnosis"}}
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, status="active", **changes))
    second = eval_api.upsert_sample(sample(key, **changes))
    assert second.sample_version == first.sample_version + 1
    assert second.status == "draft_unverified" and second.source_task_id == "prod-task"
    assert eval_api.verify_sample_repro(key, second.sample_version).verified
    assert (
        eval_api.get_sample_version(key, first.sample_version).content_sha256
        == first.content_sha256
    )
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, source_task_id="another-task", **changes))


def test_frozen_input_bytes_and_repro_observation(eval_api, storage, key):
    build = json.loads((ROOT / "fixtures/collector_history.json").read_bytes())["builds"][0]
    log = f"$ {build['command']}\ncore: {build['error']}\nexit=1\n"
    bundle = json.dumps(
        {
            "files": {"core/pom.xml": build["before"] + "\n"},
            "failure_log": log,
        }
    ).encode()
    uri = storage.put_bytes("incoming/reused-input", bundle)
    req = sample(key, source_task_id="task", problem_input_uri=uri)
    metadata = req.repro_env_meta.model_copy(
        update={
            "container_image_ref": "jdk17",
            "expected_failure_fingerprint": build["error"],
        }
    )
    first = eval_api.upsert_sample(req.model_copy(update={"repro_env_meta": metadata}))
    assert first.problem_input_uri != uri
    assert eval_api.verify_sample_repro(key, first.sample_version).verified
    frozen = eval_api.freeze_dataset_release(
        DatasetFreezeRequest(dataset_version=key, sample_ids=[key])
    )
    baseline = batch(key, arm="baseline", idempotency_key=f"baseline-{key}")
    assert (
        eval_api.get_run_status(eval_api.trigger_run(baseline).run_uuid).actual_sample_version == 1
    )
    storage.put_bytes("incoming/reused-input", log.replace(build["error"], "clean build").encode())
    assert storage.get_bytes(first.problem_input_uri) == bundle
    second = eval_api.upsert_sample(sample(key, problem_input_uri=uri))
    assert second.sample_version == 2 and second.content_sha256 != first.content_sha256
    assert not eval_api.verify_sample_repro(key, second.sample_version).verified
    assert eval_api.get_dataset_release(key) == frozen
    assert (
        eval_api.get_run_status(eval_api.trigger_run(batch(key)).run_uuid).actual_sample_version
        == 1
    )
    storage.put_bytes(urlsplit(first.problem_input_uri).path.lstrip("/"), b"changed frozen bytes")
    with pytest.raises(ConflictError):
        eval_api.trigger_run(batch(key, repeat_idx=2, idempotency_key=f"another-{key}"))


@pytest.mark.parametrize(
    "log",
    [
        b"$ mvn verify\ncompiler error\nexit=0\n",
        b"$ another command\ncompiler error\nexit=1\n",
        b"$ mvn verify\nconnection timeout\nexit=1\n",
        b"no observed exit",
    ],
)
def test_production_repro_disagrees_with_observed_failure(eval_api, storage, key, log):
    uri = storage.put_bytes("incoming/failed-repro", log)
    v = eval_api.upsert_sample(sample(key, source_task_id="prod", problem_input_uri=uri))
    result = eval_api.verify_sample_repro(key, v.sample_version)
    assert (result.verified, result.status, result.repro_verified_at) == (
        False,
        "suspect_defect",
        None,
    )


def test_patch_only_changes_supplied_fields_and_serializes_concurrent_edits(eval_api, key):
    old = active(eval_api, key, source_task_id="prod-task")
    patches = [EvalSamplePatchRequest(difficulty="hard"), EvalSamplePatchRequest(language="cpp")]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda patch: eval_api.patch_sample(key, patch), patches))
    latest = max(results, key=lambda row: row.sample_version)
    assert latest.sample_version == 3
    assert latest.difficulty == "hard" and latest.language == "cpp"
    assert latest.source_task_id == old.source_task_id and latest.status == "draft_unverified"
    excluded = eval_api.patch_sample(key, EvalSamplePatchRequest(status="excluded"))
    assert excluded.status == "excluded" and excluded.sample_version == latest.sample_version
    with pytest.raises(ConflictError):
        eval_api.patch_sample(key, EvalSamplePatchRequest(status="active"))


def test_tag_groups_combine_and_or_and_explicit_tag_membership(eval_api, key):
    active(eval_api, key, custom_tags=["smoke", "nightly"])
    active(eval_api, key + "-py", language="python", build_tool="pip", custom_tags=["other"])
    release = DatasetFreezeRequest(dataset_version=key, sample_ids=[key, key + "-py"])
    eval_api.freeze_dataset_release(release)
    filters = sample(key).model_dump(
        mode="json",
        include={
            "language",
            "build_tool",
            "eval_category_code",
            "difficulty",
            "entry_scenario",
            "expected_disposition",
            "product_id",
            "is_must_pass",
        },
    )
    filters.update(language=["java", "cpp"], custom_tags={"in": ["absent", "smoke"]})
    result = eval_api.query_samples(
        SampleTagQueryRequest(
            dataset_version=key,
            rules=[
                {"filters": filters, "repeats": 3},
                {"filters": {"custom_tags": ["smoke", "nightly"]}, "repeats": 2},
                {"filters": {"language": "python"}, "repeats": 1},
            ],
        )
    )
    assert [(r.sample_id, r.repeats) for r in result.deduped_samples] == [
        (key, 3),
        (key + "-py", 1),
    ]
    assert (result.paired_runs, result.total_executions) == (4, 8)
    with pytest.raises(ValidationError):
        SampleTagQueryRequest(rules=[{"filters": {"custom_tags": {"in": []}}}])


def test_foreign_bundle_rejected_and_repro_metadata_change_needs_fresh_check(eval_api, key):
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, problem_input_uri="s3://other-bucket/unmanaged"))
    old = active(eval_api, key, source_task_id="prod-task")
    metadata = old.repro_env_meta.model_copy(update={"expected_failure_fingerprint": "wrong"})
    edited = eval_api.patch_sample(key, EvalSamplePatchRequest(repro_env_meta=metadata))
    assert (edited.sample_version, edited.status) == (2, "draft_unverified")
    result = eval_api.verify_sample_repro(key, 2)
    assert not result.verified and result.status == "suspect_defect"


@pytest.mark.parametrize("mode", ["fabricated_failure", "wrong_image", "unrelated_source"])
def test_repro_requires_trusted_fixture_for_input_and_image(eval_api, storage, key, mode):
    log = (ROOT / "fixtures/ba_and_mr_samples/alpha/failure.log").read_bytes()
    data = log
    image = "jdk11"
    fingerprint = "release version 17"
    if mode == "fabricated_failure":
        fingerprint = "invented compile failure"
        data = b"$ mvn verify\ninvented compile failure\nexit=1\n"
    elif mode == "wrong_image":
        image = "jdk21"
    else:
        data = json.dumps(
            {"files": {"pom.xml": "<project/>"}, "failure_log": log.decode()}
        ).encode()
    uri = storage.put_bytes("incoming/claim", data)
    request = sample(key, source_task_id="task", problem_input_uri=uri)
    meta = request.repro_env_meta.model_copy(
        update={
            "container_image_ref": image,
            "expected_failure_fingerprint": fingerprint,
        }
    )
    version = eval_api.upsert_sample(request.model_copy(update={"repro_env_meta": meta}))
    result = eval_api.verify_sample_repro(key, version.sample_version)
    assert (result.status, result.verified, result.repro_verified_at) == (
        "suspect_defect",
        False,
        None,
    )


@pytest.mark.parametrize("difficulty", ["easy", "medium", "hard"])
def test_repro_reads_the_complete_versioned_source_layout(eval_api, storage, key, difficulty):
    fixtures = ROOT / "fixtures"
    build = json.loads((fixtures / "eval_builds.json").read_bytes())[0]
    layout = json.loads((fixtures / "eval_inputs/module_layouts.json").read_bytes())[difficulty]
    context = {**build, "project": "core", "image": "jdk17"}
    files = {
        path.format_map(context): content.format_map(context) for path, content in layout.items()
    }
    files["core/pom.xml"] = build["before"] + "\n"
    bundle = {
        "files": files,
        "failure_log": f"$ {build['command']}\ncore: {build['error']}\nexit=1\n",
    }
    uri = storage.put_bytes("incoming/with-sources", json.dumps(bundle).encode())
    current = sample(key, source_task_id="task", difficulty=difficulty, problem_input_uri=uri)
    meta = current.repro_env_meta.model_copy(
        update={
            "container_image_ref": "jdk17",
            "expected_failure_fingerprint": build["error"],
        }
    )
    current = current.model_copy(update={"repro_env_meta": meta})
    version = eval_api.upsert_sample(current)
    assert eval_api.verify_sample_repro(key, version.sample_version).verified
    files["ci/build.env"] = "BUILD_IMAGE=jdk21"
    storage.put_bytes("incoming/with-sources", json.dumps(bundle).encode())
    changed = eval_api.upsert_sample(current)
    assert changed.sample_version == version.sample_version + 1
    assert not eval_api.verify_sample_repro(key, changed.sample_version).verified


def test_phase_one_sample_writes_use_regression_split(eval_api, key):
    # The enum reserves future values, while the phase-one writer admits regression samples.
    for reserved in ("dev", "holdout"):
        with pytest.raises(ConflictError):
            eval_api.upsert_sample(sample(key, split=reserved))
    assert eval_api.upsert_sample(sample(key)).split == "regression"


def _seed_pre_ticket_version(db, storage, sample_id):
    """Recreate a Ticket 03 version with a managed, mutable input URI and no byte digest."""
    import hashlib

    from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion

    uri = storage.put_bytes("incoming/pre-ticket", b"original frozen input")
    request = sample(sample_id, problem_input_uri=uri, status="active")
    payload = request.model_dump(mode="json", exclude={"status"})
    payload["scoring_spec_json"].update(
        expected_disposition=payload["expected_disposition"],
        expected_route=payload["expected_route"],
    )
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()
    inputs = {
        name: payload.pop(name)
        for name in ("problem_input_uri", "scoring_spec_json", "repro_env_meta")
    }
    with db.begin() as conn:
        conn.execute(
            EvalSample.__table__.insert().values(**payload, status="active", current_version=1)
        )
        conn.execute(
            EvalSampleVersion.__table__.insert().values(
                sample_id=sample_id,
                sample_version=1,
                content_sha256=digest,
                tags_snapshot=payload,
                **inputs,
            )
        )
    return uri


def test_pre_ticket_managed_version_binds_first_input_across_concurrent_arms_and_restart(
    eval_api, eval_db, storage, key, monkeypatch
):
    from threading import Barrier

    from bwd.adapters.mock import eval_evidence
    from bwd.apps.bootstrap import build_ports
    from bwd.kernel.settings import Settings
    from bwd.ports.eval_service import EvalTriggerRequest

    uri = _seed_pre_ticket_version(eval_db, storage, key)
    release = eval_api.freeze_dataset_release(
        DatasetFreezeRequest(dataset_version=key, sample_ids=[key])
    )
    initial = eval_api.get_sample_version(key, 1)
    settings = Settings(storage_bucket=storage.bucket)
    other = build_ports(settings, engine=eval_db).eval_service
    original_get = type(storage).get_bytes
    source_reads = []

    def track_original(store, ref):
        data = original_get(store, ref)
        if ref == uri:
            source_reads.append(data)
            storage.put_bytes("incoming/pre-ticket", b"different input")
        return data

    monkeypatch.setattr(type(storage), "get_bytes", track_original)
    executed = []
    real_complete = eval_evidence.complete

    def observe(run, version, *args):
        executed.append(version.problem_input_uri)
        return real_complete(run, version, *args)

    monkeypatch.setattr(eval_evidence, "complete", observe)
    barrier = Barrier(2)

    def submit(service, arm):
        barrier.wait(timeout=10)
        return service.trigger_run(batch(key, arm=arm, idempotency_key=f"{arm}-{key}"))

    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(submit, service, arm)
            for service, arm in ((eval_api, "baseline"), (other, "candidate"))
        ]
        runs = [future.result() for future in futures]
    restarted = build_ports(settings, engine=eval_db).eval_service
    runs.append(restarted.trigger_run(EvalTriggerRequest(eval_id=key)))
    assert all(restarted.get_run_status(r.run_uuid).actual_sample_version == 1 for r in runs)
    assert source_reads == [b"original frozen input"]
    assert len(executed) == 3 and len(set(executed)) == 1 and executed[0] != uri
    assert storage.get_bytes(executed[0]) == b"original frozen input"
    assert (
        restarted.get_sample_version(key, 1) == initial
        and restarted.get_dataset_release(key) == release
    )
    storage.put_bytes(urlsplit(executed[0]).path.lstrip("/"), b"tampered pinned copy")
    with pytest.raises(ConflictError):
        restarted.trigger_run(EvalTriggerRequest(eval_id=key))


def test_pre_ticket_managed_input_with_unprovable_previous_run_fails_closed(
    eval_api, eval_db, storage, key
):
    import hashlib

    from bwd.kernel.models.legacy_eval import EvalRun
    from bwd.ports.eval_service import EvalTriggerRequest

    _seed_pre_ticket_version(eval_db, storage, key)
    old = batch(key, arm="baseline", idempotency_key=f"old-{key}")
    data = old.model_dump(mode="json", exclude={"idempotency_key"})
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with eval_db.begin() as conn:
        conn.execute(
            EvalRun.__table__.insert().values(
                run_uuid=key,
                batch_run_id=old.batch_run_id,
                sample_id=key,
                sample_version=1,
                arm="baseline",
                repeat_idx=1,
                idempotency_key=old.idempotency_key,
                request_payload_sha256=digest,
                execution_status="completed",
            )
        )
    assert eval_api.trigger_run(old).run_uuid == key
    unrelated = batch(key, batch_run_id="new-batch", idempotency_key=f"new-{key}")
    assert eval_api.trigger_run(unrelated).run_uuid != key
    assert eval_api.trigger_run(EvalTriggerRequest(eval_id=key)).run_uuid != key
    with pytest.raises(ConflictError, match="prior input"):
        eval_api.trigger_run(batch(key))

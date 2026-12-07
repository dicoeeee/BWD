"""Ticket 03 sample and run builders shared across legacy service contract tests."""

import hashlib
import json

from sqlalchemy.orm import Session

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import EvalSampleUpsertRequest, EvalTriggerRequest


def sample(key, **changes):
    fields = dict(
        sample_id=key,
        lineage_id=f"lin_unk_{key}",
        product_id="alpha",
        language="java",
        build_tool="maven",
        eval_category_code="build/dependency",
        difficulty="medium",
        entry_scenario="mr_pipeline",
        skill_runtime_context="inline_ci_job",
        expected_disposition="must_fix",
        expected_route="standard_flow",
        is_must_pass=True,
        custom_tags=["smoke"],
        problem_input_uri="s3://inputs/java",
        scoring_spec_json={"suite": ["unit"]},
        repro_env_meta=dict(
            container_image_ref="jdk11",
            repro_build_cmd="mvn verify",
            expected_failure_fingerprint="compiler",
            preexisting_dirty_files=[],
        ),
    )
    return EvalSampleUpsertRequest(**(fields | changes))


def active(api, key, **changes):
    version = api.upsert_sample(sample(key, **changes))
    assert api.verify_sample_repro(key, version.sample_version).verified
    return version


def batch(key, **changes):
    fields = dict(
        sample_id=key,
        sample_version=1,
        batch_run_id=f"batch-{key}",
        arm="candidate",
        repeat_idx=1,
        idempotency_key=f"run-{key}",
        bwd_snapshot_id="kb1",
        product_id="alpha",
        skill_download_config={},
        expected_enterprise_bundle_sha256=compute_tree_digest(ROOT / "fixtures/mini_skill_repo"),
    )
    return EvalTriggerRequest(**(fields | changes))


def restore_legacy_head(engine, current, **tags):
    """Emulate a pre-ticket writer's mutable head and matching immutable version snapshot."""
    payload = current.model_dump(
        mode="json", exclude={"content_sha256", "sample_version", "status"}
    )
    payload.update(tags)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with Session(engine) as db, db.begin():
        head = db.get_one(EvalSample, current.sample_id)
        row = db.get_one(EvalSampleVersion, (current.sample_id, current.sample_version))
        row.tags_snapshot = row.tags_snapshot | tags
        row.content_sha256 = hashlib.sha256(raw.encode()).hexdigest()
        for name, value in tags.items():
            setattr(head, name, value)

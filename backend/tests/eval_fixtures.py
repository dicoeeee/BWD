"""Ticket 03 sample and run builders shared across legacy service contract tests."""

import hashlib
import json
from contextlib import contextmanager
from threading import Event

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import EvalSampleUpsertRequest, EvalTriggerRequest, SampleWriteScope

REVIEWER = SampleWriteScope(is_bwd_reviewer=True)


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
    version = api.upsert_sample(sample(key, **changes), actor=REVIEWER)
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


def seed_pre_ticket_version(db, storage, sample_id):
    """Recreate a Ticket 03 version with a managed, mutable input URI and no byte digest."""
    uri = storage.put_bytes("incoming/pre-ticket", b"original frozen input")
    request = sample(sample_id, problem_input_uri=uri, status="active")
    payload = request.model_dump(
        mode="json", exclude={"status", "sample_tier", "sample_grade", "project_id", "repo_id"}
    )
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
            EvalSample.__table__.insert().values(
                **payload, status="active", current_version=1, sample_grade="p0_must_pass"
            )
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


@contextmanager
def locked_sample_edit(engine, key):
    waiting = Event()

    def observe(_conn, _cursor, statement, _params, _ctx, _many):
        if "pg_advisory_xact_lock" in statement:
            waiting.set()

    with engine.begin() as db:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": "sample:" + key}
        )
        event.listen(engine, "before_cursor_execute", observe)
        try:
            yield db, waiting
        finally:
            event.remove(engine, "before_cursor_execute", observe)

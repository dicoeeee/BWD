"""First freeze must execute the reviewed plan, even when two workloads look identical."""

from uuid import uuid4

import pytest
from eval_fixtures import REVIEWER
from manifest_fixtures import databases, sample, setup, submission

from bwd.domains.evaluation.facade import BatchSubmit, PreviewRequest
from bwd.kernel.errors import ConflictError
from bwd.ports.eval_service import EvalSamplePatchRequest

__all__ = ["databases", "setup"]


def status(service, key, active):
    row = service.patch_sample(
        key, EvalSamplePatchRequest(status="active" if active else "suspect_defect"), actor=REVIEWER
    )
    assert row.sample_version == 1


def preview(domain, body):
    return domain.preview_plan(
        PreviewRequest(
            dataset_version=body.dataset_version,
            rules=body.rules,
            skill_id=body.skill_id,
            is_standard_release=body.is_standard_release,
            optimization_goal=body.optimization_goal,
            policy_migrations=body.policy_migrations,
        )
    )


def reviewed(body, plan):
    return BatchSubmit.model_validate(
        body.model_dump(mode="json") | {"expected_plan_sha256": plan.plan_sha256}
    )


@pytest.mark.parametrize("change", ["remove", "swap", "same-members", "tier", "empty"])
def test_stale_plan_has_no_manifest_or_dispatch(setup, monkeypatch, change):
    domain, service = setup
    first, second, target = [uuid4().hex for _ in range(3)]
    sample(service, first, is_must_pass=True)
    options = {"product_id": "shared", "sample_tier": "generic"} if change == "tier" else {}
    sample(service, second, is_must_pass=True, **options)
    sample(service, target)
    rules = [{"filters": {"sample_id": target}}]
    if change == "same-members":
        rules = [{"repeats": 1}]
    if change == "empty":
        rules = [{"filters": {"language": "cpp"}}]
    req = submission(service, [first, second, target], rules=rules)
    status(service, second, False)
    original = preview(domain, req)
    assert original.plan_sha256 == preview(domain, req).plan_sha256
    status(service, first, False)
    if change in {"swap", "tier", "same-members"}:
        status(service, second, True)
    current = preview(domain, req)
    assert current.plan_sha256 != original.plan_sha256
    if change in {"swap", "tier", "same-members"}:
        assert current.paired_runs == original.paired_runs
        assert current.estimated_container_hours == original.estimated_container_hours
    if change == "same-members":
        assert current.deduped_samples == original.deduped_samples
        assert current.required_scoped_p0 == original.required_scoped_p0
    if change == "empty":
        assert current.paired_runs == 0
    with monkeypatch.context() as m:
        m.setattr(
            service, "trigger_run", lambda run: pytest.fail(f"stale dispatch {run.sample_id}")
        )
        with pytest.raises(ConflictError) as exc:
            domain.create_batch(reviewed(req, original))
    assert exc.value.code == "EVAL_PLAN_CHANGED"
    assert service.list_batch_runs(req.batch_run_id) == []
    assert domain.list_batches() == []
    if current.paired_runs:
        saved = domain.create_batch(reviewed(req, current))
        assert [(s.sample_id, s.repeats) for s in saved.frozen_samples] == [
            (s.sample_id, s.repeats) for s in current.deduped_samples
        ]


def test_retry_uses_frozen_plan_after_live_p0_change(setup):
    domain, service = setup
    key = uuid4().hex
    sample(service, key, is_must_pass=True)
    req = submission(service, [key], rules=[{"repeats": 2}])
    checked = reviewed(req, preview(domain, req))
    saved = domain.create_batch(checked)
    ids = {r.run_uuid for r in service.list_batch_runs(req.batch_run_id)}
    assert len(ids) == 4
    status(service, key, False)
    assert preview(domain, req).plan_sha256 != checked.expected_plan_sha256
    replay = domain.create_batch(checked)
    assert replay.frozen_samples == saved.frozen_samples
    assert {r.run_uuid for r in service.list_batch_runs(req.batch_run_id)} == ids
    with pytest.raises(ConflictError):
        domain.create_batch(reviewed(req, preview(domain, req)))


def test_equal_workload_with_different_migration_baseline_requires_reconfirmation(setup):
    domain, service = setup
    key = uuid4().hex
    for language in ("java", "cpp"):
        sample(
            service,
            key,
            language=language,
            expected_disposition="must_handoff_or_ban",
            expected_route="policy_ban",
        )
    sample(service, key)
    req = submission(
        service,
        [key],
        policy_migrations=[
            {
                "sample_id": key,
                "baseline_sample_version": 1,
                "candidate_sample_version": 3,
                "confirmed": True,
            }
        ],
    )
    old = preview(domain, req)
    migration = req.policy_migrations[0].model_copy(update={"baseline_sample_version": 2})
    changed = req.model_copy(update={"policy_migrations": (migration,)})
    new = preview(domain, changed)
    assert old.deduped_samples == new.deduped_samples
    assert old.estimated_container_hours == new.estimated_container_hours
    assert old.plan_sha256 != new.plan_sha256
    with pytest.raises(ConflictError):
        domain.create_batch(reviewed(changed, old))
    assert not service.list_batch_runs(req.batch_run_id) and not domain.list_batches()


def test_preview_digest_is_order_independent_but_covers_per_sample_repeats(setup, monkeypatch):
    domain, service = setup
    a, b = uuid4().hex, uuid4().hex
    for key in (a, b):
        sample(service, key, is_must_pass=True)
    req = submission(
        service,
        [a, b],
        rules=[
            {"filters": {"sample_id": a}, "repeats": 2},
            {"filters": {"sample_id": b}, "repeats": 1},
        ],
    )
    original = preview(domain, req)
    query = service.query_samples

    def reverse(request):
        result = query(request)
        return result.model_copy(
            update={"deduped_samples": tuple(reversed(result.deduped_samples))}
        )

    monkeypatch.setattr(service, "query_samples", reverse)
    assert preview(domain, req).plan_sha256 == original.plan_sha256
    rules = tuple(r.model_copy(update={"repeats": 3 - r.repeats}) for r in req.rules)
    swapped = req.model_copy(update={"rules": rules})
    assert preview(domain, swapped).paired_runs == original.paired_runs
    with pytest.raises(ConflictError):
        domain.create_batch(reviewed(swapped, original))
    assert not service.list_batch_runs(req.batch_run_id)


def test_api_checks_digest_before_freeze_and_replays_frozen_members(
    verified_candidate, eval_client, engine
):
    from eval_fixtures import sample as data
    from s8_fixtures import EVAL, bind, checked
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from bwd.kernel.models import EvalBatchManifest, EvalRun

    http = eval_client
    key = "preview-16"
    for name in ("target", "required"):
        payload = data(name, status="active", is_must_pass=name == "required")
        checked(http.post(EVAL + "/samples", json=payload.model_dump(mode="json")))
    dataset = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": key}))
    query = dict(
        dataset_version=key,
        is_standard_release=True,
        optimization_goal="efficiency",
        rules=[
            {"filters": {"sample_id": "target"}, "repeats": 2},
            *verified_candidate["recommended_eval_tags"],
        ],
    )
    first = checked(http.post(EVAL + "/samples/query", json=query))
    ref = {k: verified_candidate[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    body = bind(
        dict(
            query,
            batch_run_id=key,
            gate_rule_version="v2",
            dataset_manifest_sha256=dataset["manifest_sha256"],
            baseline_skill_ref=ref,
            expected_plan_sha256=first["plan_sha256"],
        ),
        verified_candidate,
    )
    path = EVAL + "/samples/required"
    batches = EVAL + "/batches"
    checked(http.patch(path, json={"status": "suspect_defect"}))
    rejected = http.post(batches, json=body)
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "EVAL_PLAN_CHANGED", rejected.text
    with Session(engine) as db:
        assert db.get(EvalBatchManifest, key) is None
        assert db.scalar(select(EvalRun).where(EvalRun.batch_run_id == key)) is None
    fresh = checked(http.post(EVAL + "/samples/query", json=query))
    body["expected_plan_sha256"] = fresh["plan_sha256"]
    saved = checked(http.post(batches, json=body))
    assert saved["frozen_samples"] == fresh["planned_samples"]
    initial = checked(http.get(batches + "/" + key))
    checked(http.patch(path, json={"status": "active"}))
    assert checked(http.post(batches, json=body)) == saved
    after = checked(http.get(batches + "/" + key))
    assert {r["run_uuid"] for r in after["runs"]} == {r["run_uuid"] for r in initial["runs"]}
    assert len(after["runs"]) == fresh["total_executions"] > 0

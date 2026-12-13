from eval_fixtures import REVIEWER, seed_pre_ticket_version
from sqlalchemy import event, inspect

from bwd.ports.eval_service import EvalSamplePatchRequest, SampleRef, SampleTagQueryRequest


def test_routing_projects_immutable_coordinates_in_legacy_only_db(eval_api, eval_db, storage, key):
    assert inspect(eval_db).get_table_names(schema="public") == []
    seed_pre_ticket_version(eval_db, storage, key)
    old_ref = SampleRef(sample_id=key, sample_version=1)
    new_ref = SampleRef(sample_id=key, sample_version=2)
    projections = []

    def observe_sql(_conn, _cursor, statement, _parameters, _context, _many):
        if "SELECT" in statement and "eval_sample_versions" in statement:
            projections.append(statement.split("FROM", 1)[0])

    event.listen(eval_db, "before_cursor_execute", observe_sql)
    try:
        assert eval_api.list_sample_routing(()) == []
        (old,) = eval_api.list_sample_routing((old_ref,))
        assert (old.sample_tier, old.product_id, old.is_must_pass) == ("product", "alpha", True)
        assert old in eval_api.list_sample_routing()
    finally:
        event.remove(eval_db, "before_cursor_execute", observe_sql)
    assert len(projections) == 2
    assert all(
        field not in projection
        for projection in projections
        for field in ("scoring_spec_json", "problem_input_uri", "repro_env_meta", "content_sha256")
    )

    newer = eval_api.patch_sample(key, EvalSamplePatchRequest(product_id="beta"), actor=REVIEWER)
    assert newer.sample_version == 2
    old, new = eval_api.list_sample_routing((new_ref, old_ref))
    assert (old.product_id, new.product_id) == ("alpha", "beta")
    assert old not in eval_api.list_sample_routing()
    assert new in eval_api.list_sample_routing()
    assert not eval_api.query_samples(
        SampleTagQueryRequest(eligible_refs=(old_ref,))
    ).deduped_samples
    eval_api.patch_sample(key, EvalSamplePatchRequest(status="excluded"), actor=REVIEWER)
    assert new not in eval_api.list_sample_routing()
    assert eval_api.list_sample_routing((new_ref,)) == [new]

import json

from eval_fixtures import sample
from fastapi.testclient import TestClient
from s8_fixtures import (
    EVAL,
    PROFILE,
    WB,
    bind,
    checked,
    manual,
    profile_change,
    review,
    s8_repos,
    verify,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.apps.api.main import create_app
from bwd.kernel.models import S8CheckReceipt
from bwd.kernel.models.legacy_eval import EvalRun

__all__ = ["s8_repos"]


def test_real_receipt_and_non_mustpass_migration(s8_repos, demo_targets):
    engine, _, _ = demo_targets
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        key = "policy-target"
        for disp, route in [("must_handoff_or_ban", "policy_ban"), ("must_fix", "standard_flow")]:
            data = sample(
                key,
                is_must_pass=False,
                expected_disposition=disp,
                expected_route=route,
                eval_category_code="build/toolchain",
                status="active",
            )
            checked(http.post(EVAL + "/samples", json=data.model_dump(mode="json")))
        ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "pair"}))
        p = checked(
            manual(
                http,
                s8_repos,
                PROFILE,
                change=profile_change,
                recommended_eval_tags=[{"filters": {"language": "rust"}}],
            )
        )
        assert p["affected_eval_sample_ids"] == [key]
        (migration,) = p["policy_migrations"]
        assert migration["sample_id"] == key and migration["baseline_sample_version"] == 1
        assert migration["candidate_sample_version"] == 2 and not migration["confirmed"]
        assert (
            review(
                http,
                p,
                confirmed_migration_ids=[key],
                migration_versions=[
                    {"sample_id": key, "baseline_sample_version": 1, "candidate_sample_version": 3}
                ],
            ).status_code
            == 409
        )
        checked(
            review(
                http,
                p,
                confirmed_migration_ids=[key],
                migration_versions=[
                    {"sample_id": key, "baseline_sample_version": 1, "candidate_sample_version": 2}
                ],
            )
        )
        r = checked(verify(http, p))
        assert r["recommended_eval_tags"] == [{"filters": {"language": "rust"}, "repeats": 1}]
        body = bind(
            dict(
                batch_run_id="paired",
                dataset_version="pair",
                dataset_manifest_sha256=ds["manifest_sha256"],
                gate_rule_version="v1",
                optimization_goal="efficiency",
                rules=[{"filters": {"language": "rust"}}],
                baseline_skill_ref={
                    k: r[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")
                },
            ),
            r,
        )
        for change in [
            {"s8b_receipt_id": "missing"},
            {"s8b_receipt_id": p["s8a_receipt_id"]},
            {
                "candidate_skill_ref": body["candidate_skill_ref"]
                | {"generic_skill_sha256": "0" * 64}
            },
            {
                "candidate_skill_ref": body["candidate_skill_ref"]
                | {"enterprise_bundle_sha256": "0" * 64}
            },
            {
                "candidate_skill_ref": body["candidate_skill_ref"]
                | {"skill_download_config": {"candidate_tag": "wrong"}}
            },
        ]:
            resp = http.post(EVAL + "/batches", json=body | change)
            assert resp.status_code == 409, resp.text
        first = checked(manual(http, s8_repos))
        second = checked(manual(http, s8_repos, change=lambda s: s + "另一份改稿。\n"))
        checked(review(http, first))
        checked(review(http, second))
        assert verify(http, first, second).status_code == 409
        with Session(engine) as db:
            failed_id = db.scalars(
                select(S8CheckReceipt.receipt_id).where(
                    S8CheckReceipt.stage == "s8b", S8CheckReceipt.blocking_error.is_not(None)
                )
            ).one()
        assert (
            http.post(EVAL + "/batches", json=body | {"s8b_receipt_id": failed_id}).status_code
            == 409
        )
        assert checked(http.get(WB + "/s8b/receipts")) == [r]
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(EvalRun)) == 0
        batch = checked(http.post(EVAL + "/batches", json=body))
        (pair,) = batch["frozen_samples"]
        assert batch["s8b_passed"] and batch["s8b_receipt_id"] == r["receipt_id"]
        assert batch["paired_runs"] == 1 and pair["is_policy_migrated"]
        assert (pair["baseline_sample_version"], pair["candidate_sample_version"]) == (1, 2)
        assert "S8B_EVIDENCE" not in json.dumps(batch["gate_report_json"])

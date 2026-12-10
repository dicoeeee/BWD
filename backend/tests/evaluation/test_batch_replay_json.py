"""Batch submissions bind each arm's JSON download configuration to the batch ID."""

import hashlib
import json
from copy import deepcopy

import pytest
from eval_fixtures import sample
from s8_fixtures import bind

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT


@pytest.mark.parametrize(
    ("arm", "original", "replacement"),
    [
        ("baseline", True, 1),
        ("candidate", 0, False),
        ("candidate", "1", 1),
        ("baseline", None, "null"),
        ("candidate", 1e20, False),
        ("baseline", -0.0, None),
    ],
    ids=[
        "boolean-to-number",
        "number-to-boolean",
        "string-to-number",
        "null-to-string",
        "jsonb-exponent",
        "jsonb-negative-zero",
    ],
)
def test_batch_replay_checks_nested_json_values(
    verified_candidate, eval_client, arm, original, replacement
):
    api = "/api/v1/eval"
    sample_body = sample("replay", status="active").model_dump(mode="json")
    assert eval_client.post(f"{api}/samples", json=sample_body).is_success
    release = eval_client.post(f"{api}/datasets/freeze", json={"dataset_version": "replay"})
    assert release.is_success
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
    body = {
        "batch_run_id": "replay",
        "dataset_version": "replay",
        "dataset_manifest_sha256": release.json()["manifest_sha256"],
        "gate_rule_version": "v1",
        "optimization_goal": "effectiveness",
        "baseline_skill_ref": skill.copy(),
        "candidate_skill_ref": skill.copy(),
    }
    body = bind(body, verified_candidate)
    ref = f"{arm}_skill_ref"
    config = {"options": [{"value": original, "name": "strict"}], "platform": "mock"}
    body[ref]["skill_download_config"] = config
    first = eval_client.post(f"{api}/batches", json=body)
    assert first.status_code == 200, first.text
    first_detail = eval_client.get(f"{api}/batches/replay").json()
    assert len(first_detail["runs"]) == 2
    assert json.dumps(first.json()[ref], sort_keys=True) == json.dumps(
        first_detail[ref], sort_keys=True
    )

    reordered = deepcopy(body)
    reordered[ref]["skill_download_config"] = {
        "platform": "mock",
        "options": [{"name": "strict", "value": original}],
    }
    replay = eval_client.post(f"{api}/batches", json=reordered)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    key = hashlib.sha256(
        json.dumps(["replay", "replay", 1, arm, 1, 1], separators=(",", ":")).encode()
    ).hexdigest()
    trial = eval_client.post(
        f"{api}/runs",
        json={
            "batch_run_id": "replay",
            "sample_id": "replay",
            "sample_version": 1,
            "arm": arm,
            "repeat_idx": 1,
            "product_id": "alpha",
            "idempotency_key": key,
            "expected_enterprise_bundle_sha256": first.json()[ref]["enterprise_bundle_sha256"],
            "bwd_snapshot_id": first.json()[arm + "_snapshot_id"],
            "skill_download_config": first.json()[ref]["skill_download_config"],
        },
    )
    assert trial.status_code == 200, trial.text
    assert trial.json()["run_uuid"] == next(
        r["run_uuid"] for r in first_detail["runs"] if r["arm"] == arm
    )
    reordered[ref]["skill_download_config"]["options"][0]["value"] = replacement
    conflict = eval_client.post(f"{api}/batches", json=reordered)
    assert conflict.status_code == 409, conflict.text
    assert eval_client.get(f"{api}/batches/replay").json() == first_detail

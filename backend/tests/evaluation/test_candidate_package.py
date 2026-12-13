"""Exercise receipt binding and host readback with a non-default standalone repository."""

import shutil

from eval_fixtures import sample
from fastapi.testclient import TestClient
from s8_fixtures import EVAL, GENERIC, NOTE, bind, checked, manual, review, verify
from skill_fixtures import DEFAULT, SKILLS

from bwd.apps.api.main import create_app


def test_standalone_fetch_and_no_suite_boundary(demo_targets, s8_repos, monkeypatch):
    repo = "local-skill"
    for suffix in ("", ".git"):
        shutil.copytree(s8_repos.root / (GENERIC + suffix), s8_repos.root / (repo + suffix))
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", '["local-skill"]')
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        url = f"{SKILLS}/{DEFAULT}"
        cfg = checked(
            http.patch(
                url,
                json={
                    "git_repo_id": repo,
                    "enterprise_repo_id": None,
                    "verified_enterprise_ref": None,
                },
            )
        )
        proposal = checked(manual(http, s8_repos, NOTE, repo=repo))
        checked(review(http, proposal))
        receipt = checked(verify(http, proposal))
        assert receipt["candidate_repo"] == repo and receipt["package_root"] == cfg["skill_dir"]
        checked(
            http.post(
                EVAL + "/samples", json=sample("local", status="active").model_dump(mode="json")
            )
        )
        ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "local"}))
        ref = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
        body = bind(
            dict(
                batch_run_id="standalone",
                dataset_version="local",
                dataset_manifest_sha256=ds["manifest_sha256"],
                gate_rule_version="v1",
                optimization_goal="efficiency",
                baseline_skill_ref=ref,
            ),
            receipt,
        )
        batches = EVAL + "/batches"
        coords = {
            k: receipt[k]
            for k in ("candidate_repo", "candidate_tag", "candidate_commit", "package_root")
        }
        for field in coords:
            forged = ref | {"skill_download_config": {field: "other"}}
            rejected = http.post(batches, json=body | {"candidate_skill_ref": forged})
            assert rejected.status_code == 409, (field, rejected.text)
        manifest = checked(http.post(batches, json=body))
        assert manifest["candidate_skill_ref"]["skill_download_config"] == coords
        runs = checked(http.get(batches + "/standalone"))["runs"]
        (actual,) = [r["actual_enterprise_bundle_sha256"] for r in runs if r["arm"] == "candidate"]
        assert actual == receipt["enterprise_bundle_sha256"]
        checked(
            http.patch(
                url,
                json={"eval_dir": None, "sealed_evidence_path": None, "verified_eval_ref": None},
            )
        )
        denied = http.post(batches, json=body | {"batch_run_id": "no-suite"})
        assert denied.status_code == 409 and "offline" in denied.text
        assert http.get(batches + "/no-suite").status_code == 404
        explore = body | {
            "batch_run_id": "explore",
            "is_standard_release": False,
            "s8b_receipt_id": None,
        }
        assert not checked(http.post(batches, json=explore))["s8b_passed"]
        assert len(checked(http.get(batches + "/explore"))["runs"]) == 2

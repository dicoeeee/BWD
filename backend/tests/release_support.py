"""Real S8b, paired evaluation and Git inputs for the release integration suite."""

import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from runtime_resources import local_bucket
from seed_fixtures import configure_seed_copy, run_seed
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from bwd.adapters.mock.storage import MinioStorage
from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.kernel.models import (
    EvalBatchManifest,
    ImprovementProposal,
    KbSnapshot,
    ProblemPattern,
    S8CheckReceipt,
    Skill,
)
from bwd.kernel.settings import Settings

API = "/api/v1/releases"
DEV = "/api/v1/dev/mock-faults"
LOCAL = "ci-self-healing-local"
REVIEW = {"x-bwd-user": "reviewer"}
PROPOSAL = "demo-11b-local-handoff"
PAUSED = "PENDING_MANUAL_CONFIRM"


def evidence(name, **data):
    if root := os.getenv("BWD_RELEASE_EVIDENCE"):
        (Path(root) / (name + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n"
        )


def checked(response, name=None):
    assert response.status_code == 200, response.text
    if name:
        req = response.request
        evidence(
            name,
            method=req.method,
            url=str(req.url),
            request=json.loads(req.content or b"null"),
            response=response.json(),
        )
    return response.json()


def active(engine):
    with Session(engine) as db:
        return db.scalar(select(KbSnapshot.snapshot_id).where(KbSnapshot.is_active_release))


def refs(engine, key=LOCAL):
    with Session(engine) as db:
        s = db.get_one(Skill, key)
        return s.verified_ref, s.verified_enterprise_ref


def prepare(tmp_path, monkeypatch):
    repos = configure_seed_copy(tmp_path, monkeypatch)
    monkeypatch.setenv("BWD_PLATFORM_A_STATE_FILE", str(tmp_path / "platform.json"))
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    run = run_seed(repos)
    assert run.returncode == 0, run.stderr
    return repos


@pytest.fixture(scope="module")
def release_template(db_factory, migration_template, tmp_path_factory):
    bucket = "bwd-test-" + uuid4().hex
    settings = Settings(storage_bucket=bucket)
    root = tmp_path_factory.mktemp("release-template")
    with (
        db_factory(template=migration_template) as engine,
        local_bucket(MinioStorage(settings).client, settings),
    ):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("BWD_STORAGE_BUCKET", bucket)
            mp.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
            prepare(root, mp)
            body = freeze(engine)
        engine.dispose()
        yield root, engine.url.database, bucket, body


@pytest.fixture
def standard(release_template, db_factory, tmp_path, monkeypatch):
    root, name, bucket, body = release_template
    shutil.copytree(root / "repos", tmp_path / "repos")
    state = tmp_path / "platform.json"
    if (root / "platform.json").exists():
        shutil.copyfile(root / "platform.json", state)
    with db_factory(template=name) as engine:
        monkeypatch.setenv("BWD_STORAGE_BUCKET", bucket)
        monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
        monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path / "repos"))
        monkeypatch.setenv("BWD_PLATFORM_A_STATE_FILE", str(state))
        with TestClient(create_app(), headers=REVIEW) as client:
            yield engine, client, body.copy()


def freeze(engine):
    settings = Settings()
    kb = bootstrap.build_kb(settings, engine=engine)
    repo = "bwd-kb-alpha"
    main = kb.git.resolve_commit(repo, "main")
    path, blob = next(
        (k, v) for k, v in kb.git.read_tree(repo, main).items() if k.endswith("PIT-0001.md")
    )
    edit = kb.git.commit_candidate_edit(
        repo, "previous", path, blob.content.decode() + "\n", blob.blob_sha, "Previous KB"
    )
    previous = kb.build({repo: edit.commit_sha}).snapshot_id
    with Session(engine) as db, db.begin():
        b = db.get_one(EvalBatchManifest, "demo-gate-11b")
        receipt = db.get_one(S8CheckReceipt, b.s8b_receipt_id)
        db.execute(update(KbSnapshot).values(is_active_release=False))
        db.get_one(KbSnapshot, previous).is_active_release = True
        db.add(
            ProblemPattern(
                pattern_id="PAT-release",
                skill_id=LOCAL,
                title="Local failures",
                primary_category="build",
                status="proposed",
                representative_fingerprint="javac",
                attribution_type="profile_misconfig",
                improvement_layer="enterprise_profile",
            )
        )
        db.flush()
        db.get_one(ImprovementProposal, PROPOSAL).pattern_id = "PAT-release"
        body = dict(
            release_kind="standard",
            skill_id=LOCAL,
            batch_run_id="release-12",
            target_snapshot_id=b.candidate_snapshot_id,
            expected_old_snapshot_id=previous,
            target_skill_version=receipt.check_summary_json["candidate_tag"],
            target_generic_skill_sha256=b.s8b_generic_skill_sha256,
            target_enterprise_bundle_sha256=b.s8b_enterprise_bundle_sha256,
            proposal_ids=[PROPOSAL],
            kb_changed=True,
        )
        batch = dict(
            batch_run_id="release-12",
            skill_id=LOCAL,
            baseline_snapshot_id=previous,
            baseline_skill_ref=b.baseline_skill_ref,
            candidate_skill_ref=b.candidate_skill_ref,
            s8b_receipt_id=b.s8b_receipt_id,
            dataset_version=b.dataset_version,
            dataset_manifest_sha256=b.dataset_manifest_sha256,
            gate_rule_version="v2",
            optimization_goal="efficiency",
            rules=b.tag_query_rules,
        )
    with TestClient(create_app(settings), headers=REVIEW) as client:
        frozen = checked(client.post("/api/v1/eval/batches", json=batch))
        assert frozen["gate_status"] == "PASS", frozen["gate_report_json"]
        return body


def fault(client, mode):
    assert checked(client.post(DEV, json={"platform_a_mode": mode}))["platform_a_mode"] == mode

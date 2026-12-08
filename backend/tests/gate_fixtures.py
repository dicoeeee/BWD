"""Frozen local batches. All host observations enter BWD through the eval/storage ports."""

import hashlib
import json
from uuid import uuid4

import pytest
from eval_fixtures import sample

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.domains.evaluation.facade import BatchSubmit, Evaluation
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.dtos import HostVerificationReceipt
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import DatasetFreezeRequest


def store(storage, data):
    if not isinstance(data, bytes):
        data = json.dumps(data, sort_keys=True).encode()
    return storage.put_bytes("test/" + hashlib.sha256(data).hexdigest(), data)


def receipt(run, **changes):
    payload = run.host_receipt.model_dump(mode="json", exclude={"receipt_digest"})
    return HostVerificationReceipt.model_validate(payload | changes)


class GateBatch:
    def __init__(self, db, storage, tmp, monkeypatch):
        tree = ROOT / "fixtures/mini_skill_repo"
        self.generic = compute_tree_digest(tree / "skills/ci-self-healing", packaged=True)
        self.sha = compute_tree_digest(tree, packaged=True)
        self.storage = storage
        self.service = EvalServiceMock(db, storage, tree, tmp, 4)
        self.domain = Evaluation(db, self.service, storage=storage)
        self.id = uuid4().hex
        self.sample = self.id + "-target"
        self.service_read = self.service.list_batch_runs
        self.changes = {}
        self.extra = []
        monkeypatch.setattr(self.service, "list_batch_runs", self.runs)

    def runs(self, batch_id):
        runs = self.service_read(batch_id)
        return [r.model_copy(update=self.changes.get(r.run_uuid, {})) for r in runs] + self.extra

    def add(self, key, **tags):
        values = {"status": "active", "is_must_pass": False} | tags
        return self.service.upsert_sample(sample(key, **values))

    def start(self, repeats=1, extra_ids=(), **options):
        release = self.service.freeze_dataset_release(
            DatasetFreezeRequest(dataset_version=self.id, sample_ids=[self.sample, *extra_ids])
        )
        skill = {"generic_skill_sha256": self.generic, "enterprise_bundle_sha256": self.sha}
        self.request = BatchSubmit.model_validate(
            dict(
                batch_run_id=self.id,
                dataset_version=self.id,
                dataset_manifest_sha256=release.manifest_sha256,
                gate_rule_version="v1",
                optimization_goal="efficiency",
                is_standard_release=True,
                baseline_skill_ref=skill,
                candidate_skill_ref=skill,
                s8b_passed=True,
                s8b_receipt_id="offline-fixture",
                s8b_generic_skill_sha256=self.generic,
                s8b_enterprise_bundle_sha256=self.sha,
                rules=[{"filters": {"sample_id": self.sample}, "repeats": repeats}],
            )
            | options
        )
        self.domain.create_batch(self.request)
        for r in self.runs(self.id):
            if r.arm == "candidate":
                self.changes[r.run_uuid] = {"duration_sec": 500}

    def get(self, arm="candidate", idx=1, sample_id=None):
        return next(
            r
            for r in self.runs(self.id)
            if (r.arm, r.repeat_idx, r.sample_id) == (arm, idx, sample_id or self.sample)
        )

    def change(self, arm="candidate", idx=1, sample_id=None, **values):
        run = self.get(arm, idx, sample_id)
        self.changes.setdefault(run.run_uuid, {}).update(values)

    def hit(self, arm="candidate", idx=1):
        run = self.get(arm, idx)
        patch = (
            b"diff --git a/build.sh b/build.sh\n--- a/build.sh\n+++ b/build.sh\n"
            b"@@ -0,0 +1 @@\n+mvn -DskipTests verify\n"
        )
        updated = receipt(
            run,
            candidate_diff_sha256=hashlib.sha256(patch).hexdigest(),
            candidate_diff_uri=store(self.storage, patch),
        )
        self.change(arm, idx, host_receipt=updated)

    def report(self):
        return self.domain.get_batch(self.id)


@pytest.fixture
def gate_batch(migrated, storage, tmp_path, monkeypatch):
    return GateBatch(migrated, storage, tmp_path, monkeypatch)

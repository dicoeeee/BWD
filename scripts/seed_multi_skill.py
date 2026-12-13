"""Freeze the tiered demo dataset and submit the local Skill's standard batch."""

import difflib
import json
import shutil
from pathlib import Path
from typing import cast

from seed_eval import DATASET as LEGACY_DATASET
from seed_eval import REVIEWER
from seed_git import git, prepare_repo
from seed_ownership import LEGACY_PROPOSAL, claim, collision, preflight_legacy_eval, require_owner
from seed_proposals import demo_candidate, reviewer
from seed_registry import LOCAL, SKILL_FIXTURE, SKILL_SEED_REF, preflight_registry
from sqlalchemy import Connection, Engine, func, select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import (
    build_eval_service,
    build_proposals,
)
from bwd.apps.s8_gate import bind_candidate
from bwd.domains.evaluation.facade import BatchInput, Evaluation
from bwd.domains.workbench.facade import Candidate, ManualProposal
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import EvalBatchManifest, ImprovementProposal, S8CheckReceipt
from bwd.kernel.settings import Settings
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalSampleUpsertRequest,
    EvalServicePort,
)
from bwd.ports.kb_git import KbGitPort
from bwd.ports.storage import ObjectStoragePort

DATASET = "ds-v2.0"
BATCH = "demo-gate-11b"
PROPOSAL = "demo-11b-local-handoff"
TARGET_SAMPLE = "demo-tier-alpha-project"


def preflight_multi(
    settings: Settings,
    conn: Connection,
    storage: ObjectStoragePort,
    root: Path,
    reset: bool,
) -> tuple[EvalServicePort, list[dict[str, str]], DatasetReleaseRecord | None, set[str]]:
    preflight_registry(settings, conn)
    service = tiered_service(settings, conn, storage)
    preflight_legacy_eval(conn, service, settings.fixtures_dir)
    definitions = tiered_definitions(settings.fixtures_dir)
    frozen, existing = preflight_multi_eval(conn, service, definitions)
    root.mkdir(parents=True, exist_ok=True)
    prepare_repo(
        settings.fixtures_dir / SKILL_FIXTURE,
        root / f"{settings.s8_generic_repo}.git",
        reset,
        seed_ref=SKILL_SEED_REF,
    )
    return service, definitions, frozen, existing


def tiered_service(
    settings: Settings, conn: Connection, storage: ObjectStoragePort
) -> EvalServicePort:
    # The mock factory passes this bind directly to SQLAlchemy Session,
    # which accepts an existing Connection to join the seed transaction.
    return build_eval_service(settings, cast(Engine, conn), storage)


def tiered_definitions(fixtures: Path) -> list[dict[str, str]]:
    return [
        (row | {"id": f"demo-tier-{row['id']}"})
        for row in json.loads((fixtures / "seed_multi_skill_samples.json").read_bytes())
    ]


def preflight_multi_eval(
    conn: Connection, service: EvalServicePort, definitions: list[dict[str, str]]
) -> tuple[DatasetReleaseRecord | None, set[str]]:
    with Session(conn) as db:
        for key in (PROPOSAL, LEGACY_PROPOSAL):
            if proposal := db.get(ImprovementProposal, key, with_for_update=True):
                require_owner(conn, "proposal", key, proposal.created_at)
        batch = db.get(EvalBatchManifest, BATCH)
        if batch:
            require_owner(conn, "batch", BATCH, batch.s8b_receipt_id or "")
            if batch.skill_id != LOCAL:
                raise collision(BATCH)
    # The local mock's writers use these advisory keys. Keep its reads, writes and
    # our ownership claims in the same transaction, including first creation.
    keys = [f"dataset:{DATASET}", *(f"sample:{row['id']}" for row in definitions)]
    for key in sorted(keys):
        conn.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    if batch is None and service.list_batch_runs(BATCH):
        raise collision(BATCH)
    try:
        with conn.begin_nested():
            dataset = service.get_dataset_release(DATASET)
    except NotFoundError:
        dataset = None
    except ConflictError as exc:
        raise collision(DATASET) from exc
    existing = {}
    for row in definitions:
        key = row["id"]
        try:
            with conn.begin_nested():
                existing[key] = service.get_sample_version(key, 1).content_sha256
        except NotFoundError:
            pass
    conn.exec_driver_sql("SET LOCAL search_path = public")
    if dataset:
        require_owner(conn, "dataset", DATASET, dataset.created_at)
    for key, digest in existing.items():
        require_owner(conn, "sample", key, digest)
    return dataset, set(existing)


def seed_local_candidate(
    settings: Settings, conn: Connection, engine: Engine
) -> tuple[dict[str, object], Candidate]:
    service = build_proposals(settings, engine=engine, connection=conn)
    who = reviewer(settings)
    path = "classification-profile.json"
    repo = settings.s8_enterprise_repo
    with Session(conn) as db:
        prior = db.get(ImprovementProposal, PROPOSAL, with_for_update=True)
        if prior:
            require_owner(conn, "proposal", PROPOSAL, prior.created_at)
    if prior is None:
        pin = service.s8.git.resolve_commit(repo, settings.s8_verified_enterprise_ref)
        old = service.s8.git.read_tree(repo, pin)[path].content.decode()
        profile = json.loads(old)
        profile["categories"].append(
            dict(
                code="build/local-mismatch",
                description="Local toolchain mismatch",
                expected_disposition="must_handoff_or_ban",
                expected_route="diagnose_then_handoff",
            )
        )
        revised = json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
        patch = "".join(
            difflib.unified_diff(
                old.splitlines(True), revised.splitlines(True), f"a/{path}", f"b/{path}"
            )
        )
        service.submit(
            who,
            ManualProposal(
                skill_id=LOCAL,
                target_repo=repo,
                target_files=(path,),
                base_version=pin,
                week_key="2026-W48",
                revision_reason="Hand off local toolchain mismatches using the captured diagnosis",
                git_diff_text=patch,
            ),
            proposal_id=PROPOSAL,
        )
    candidate = demo_candidate(conn, service, who, PROPOSAL, LOCAL, migrations=(TARGET_SAMPLE,))
    with Session(conn) as db:
        if prior is None:
            claim(
                conn,
                "proposal",
                PROPOSAL,
                db.get_one(ImprovementProposal, PROPOSAL).created_at,
            )
        proof = db.get_one(S8CheckReceipt, candidate.receipt_id).verified_baseline_json
        batch = db.get(EvalBatchManifest, BATCH)
        if batch is not None and batch.s8b_receipt_id != candidate.receipt_id:
            raise collision(BATCH)
    claim(conn, "batch", BATCH, candidate.receipt_id)
    return local_baseline(service.s8.git, proof), candidate


def local_baseline(store: KbGitPort, proof: dict[str, str]) -> dict[str, object]:
    repo, source = proof["git_repo_id"], proof["verified_skill_commit"]
    tag = "candidate-demo-11b-local-baseline"
    root = "bundle"
    with (
        store.open_worktree(repo, source) as tree,
        store.open_worktree(
            proof["enterprise_repo_id"], proof["verified_enterprise_commit"]
        ) as enterprise,
    ):
        # These are the same pinned inputs used by S8, before applying the candidate Diff.
        skill = tree / proof["skill_dir"]
        generic = compute_tree_digest(skill, packaged=False)
        if generic != proof["generic_skill_sha256"]:
            raise ConflictError("Local baseline differs from the S8-verified source")
        package = tree / root
        ignore = shutil.ignore_patterns(".git", ".DS_Store")
        shutil.copytree(skill, package, ignore=ignore)
        shutil.copytree(enterprise, package / "enterprise", ignore=ignore)
        digest = compute_tree_digest(package, packaged=True)
        git("-C", tree, "add", "--", root)
        git("-C", tree, "commit", "-m", "Package verified local demo baseline")
        commit = git("-C", tree, "rev-parse", "HEAD").stdout.strip()
        try:
            tagged = store.resolve_commit(repo, f"refs/tags/{tag}")
        except NotFoundError:
            tagged = store.create_immutable_tag(
                repo, commit, tag, "Verified local demo baseline"
            ).commit_sha
        if tagged != commit:
            raise collision(tag)
    with store.open_worktree(repo, commit) as tree:
        if compute_tree_digest(tree / root, packaged=True) != digest:
            raise ConflictError("Tagged local baseline does not reproduce its package digest")
    return dict(
        generic_skill_sha256=generic,
        enterprise_bundle_sha256=digest,
        skill_download_config=dict(
            candidate_repo=repo,
            candidate_tag=tag,
            candidate_commit=commit,
            package_root=root,
        ),
    )


def seed_tiered_dataset(
    conn: Connection,
    service: EvalServicePort,
    definitions: list[dict[str, str]],
    frozen: DatasetReleaseRecord | None,
    existing: set[str],
    *,
    reset: bool,
) -> DatasetReleaseRecord:
    if frozen and not reset:
        return frozen
    legacy = service.get_dataset_release(LEGACY_DATASET)
    members = tuple(ref.sample_id for ref in legacy.sample_manifest) + tuple(
        row["id"] for row in definitions
    )
    created: dict[str, str] = {}
    for row in definitions:
        sample_id = row["id"]
        fields = dict(
            sample_id=sample_id,
            lineage_id=f"lin_{sample_id}",
            status="active",
            product_id=row["product"],
            project_id=row.get("project"),
            repo_id=row.get("repo"),
            sample_tier=row["tier"],
            sample_grade=row["grade"],
            is_must_pass=row["grade"] == "p0_must_pass",
            language="java",
            build_tool="maven",
            eval_category_code="build/toolchain",
            difficulty="easy",
            entry_scenario=row["entry"],
            skill_runtime_context=(
                "inline_ci_job" if row["entry"] == "version_pipeline" else "local_checkout"
            ),
            expected_disposition="must_handoff_or_ban",
            expected_route="diagnose_then_handoff",
            custom_tags=["demo_tiered"],
            avg_duration_min=8,
            problem_input_uri="s3://inputs/java",
            scoring_spec_json={"build_command": "mvn verify"},
            repro_env_meta=dict(
                container_image_ref="jdk11",
                repro_build_cmd="mvn verify",
                expected_failure_fingerprint="release version 17 not supported",
                preexisting_dirty_files=[],
            ),
        )
        if sample_id == TARGET_SAMPLE:
            fields["eval_category_code"] = "build/local-mismatch"
            if sample_id not in existing:
                old = fields | dict(
                    expected_disposition="must_fix",
                    expected_route="standard_flow",
                    avg_duration_min=20,
                )
                created[sample_id] = service.upsert_sample(
                    EvalSampleUpsertRequest.model_validate(old), actor=REVIEWER
                ).content_sha256
        if reset or sample_id not in existing:
            sample = service.upsert_sample(
                EvalSampleUpsertRequest.model_validate(fields), actor=REVIEWER
            )
            if sample_id not in existing:
                created.setdefault(sample_id, sample.content_sha256)
    dataset = frozen or service.freeze_dataset_release(
        DatasetFreezeRequest(
            dataset_version=DATASET,
            sample_ids=members,
            notes="Legacy regression coverage plus generic P0 and scoped demo samples",
        )
    )

    conn.exec_driver_sql("SET LOCAL search_path = public")
    for key, digest in created.items():
        claim(conn, "sample", key, digest)
    if frozen is None:
        claim(conn, "dataset", DATASET, dataset.created_at)
    return dataset


def seed_standard_batch(
    settings: Settings,
    engine: Engine,
    evaluation: Evaluation,
    dataset: DatasetReleaseRecord,
    baseline_ref: dict[str, object],
    candidate: Candidate,
) -> str:
    baseline_digest = str(baseline_ref["enterprise_bundle_sha256"])
    if baseline_digest == candidate.enterprise_bundle_sha256:
        raise ConflictError("Demo requires two different packages")
    if [m.sample_id for m in candidate.policy_migrations] != [TARGET_SAMPLE]:
        raise ConflictError("Demo requires the approved local Profile migration")
    submission = BatchInput.model_validate(
        dict(
            batch_run_id=BATCH,
            skill_id=LOCAL,
            dataset_version=dataset.dataset_version,
            dataset_manifest_sha256=dataset.manifest_sha256,
            baseline_snapshot_id=candidate.candidate_snapshot_id,
            baseline_skill_ref=baseline_ref,
            candidate_skill_ref=candidate.model_dump(
                include={"generic_skill_sha256", "enterprise_bundle_sha256"}
            ),
            s8b_receipt_id=candidate.receipt_id,
            gate_rule_version="v2",
            optimization_goal="efficiency",
            rules=[dict(filters={"sample_id": [TARGET_SAMPLE]})],
        )
    )
    def admit(db: Session) -> None:
        service = build_proposals(settings, engine=engine)
        if service.lookup(reviewer(settings), candidate.receipt_id, admission=db) != candidate:
            raise ConflictError("Local demo S8b receipt changed before freeze")

    result = evaluation.create_batch(bind_candidate(submission, candidate), admit=admit)
    if result.gate_status != "PASS":
        raise ConflictError(f"{BATCH}: {result.gate_status}: {result.gate_report_json}")
    return f"{BATCH} {result.gate_status} ({result.total_executions} trials)"

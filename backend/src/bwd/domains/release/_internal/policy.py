"""Bind requests to frozen manifest coordinates, then verify current obligations under lock."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import BatchManifest, release_coverage
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import EvalBatchManifest, Release
from bwd.kernel.skills import check_tree_path

from .records import active, freeze, new, receipt, refs, repository, skill, snapshot
from .types import Publish, Rollback, Services


def baseline(b: BatchManifest) -> str:
    config = b.baseline_skill_ref.get("skill_download_config", {})
    version = config.get("candidate_tag") or config.get("skill_version") or config.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ConflictError("Missing frozen Platform A baseline version")
    return version


def manifest(db: Session, who: TrustedCallerIdentity, key: str) -> BatchManifest:
    batch = db.get(EvalBatchManifest, key)
    if not batch:
        raise NotFoundError("Unknown batch")
    skill(db, who, batch.skill_id)
    return BatchManifest.model_validate(batch, from_attributes=True)


def plan(db: Session, who: TrustedCallerIdentity, q: Publish) -> Release:
    if q.release_kind != "standard":
        snapshot(db, q.target_snapshot_id)
        return new(
            who,
            q.release_kind,
            expected_old_snapshot_id=q.expected_old_snapshot_id,
            target_snapshot_id=q.target_snapshot_id,
            is_kb_only=True,
        )
    assert q.batch_run_id
    b = manifest(db, who, q.batch_run_id)
    if b.skill_id != q.skill_id:
        raise ConflictError("Batch belongs to another Skill")
    owner = skill(db, who, b.skill_id)
    if not b.is_standard_release or owner.status != "active" or not owner.eval_dir:
        raise ConflictError("Standard batch and active Skill with evaluation suite required")
    snap = snapshot(db, b.candidate_snapshot_id)
    fields = dict(
        expected_old_skill_version=baseline(b),
        expected_old_snapshot_id=b.baseline_snapshot_id,
        target_snapshot_id=snap.snapshot_id,
        target_skill_version=b.candidate_skill_ref.get("skill_download_config", {}).get(
            "candidate_tag"
        ),
        target_generic_skill_sha256=b.s8b_generic_skill_sha256,
        target_enterprise_bundle_sha256=b.s8b_enterprise_bundle_sha256,
    )
    changed = b.baseline_snapshot_id != snap.snapshot_id
    if (
        not fields["target_skill_version"]
        or not b.s8b_generic_skill_sha256
        or not b.s8b_enterprise_bundle_sha256
        or q.kb_changed not in (None, changed)
        or any(getattr(q, k) != v for k, v in fields.items() if k in q.model_fields_set)
    ):
        raise ConflictError("Request differs from the frozen release tuple")
    row = new(
        who,
        "standard",
        skill_id=b.skill_id,
        batch_run_id=b.batch_run_id,
        proposal_ids=list(q.proposal_ids),
        **fields,
    )
    freeze(row, b.baseline_skill_ref.get("enterprise_bundle_sha256"))
    if q.is_kb_only not in (None, row.is_kb_only) or (row.is_kb_only and not changed):
        raise ConflictError("Conflicting KB-only flag or empty release")
    return row


def verify(
    db: Session,
    svc: Services,
    who: TrustedCallerIdentity,
    b: BatchManifest,
    row: Release | None = None,
    *,
    recheck: bool = False,
) -> None:
    owner = skill(db, who, b.skill_id)
    if not (
        b.is_standard_release
        and owner.status == "active"
        and owner.eval_dir
        and b.gate_status == "PASS"
        and b.s8b_passed
        and b.s8b_receipt_id
    ):
        raise ConflictError("Standard release requires an active Skill, suite, S8b and PASS gate")
    reasons = release_coverage(db, svc.evaluation.service, b)
    if reasons:
        raise ConflictError(", ".join(reasons))
    target = snapshot(db, b.candidate_snapshot_id)
    # Query before taking the transaction-scoped Workbench lock. A recheck
    # with KB already on target precedes an external upload, so read only.
    # Completion re-locks and verifies the proposals in the app callback.
    live = None if recheck else svc.platform.get_active_version(owner.platform_a_name)
    lock = row is not None and (not recheck or active(db) != row.target_snapshot_id)
    c = svc.candidate(db, who, b.s8b_receipt_id, lock)
    ref = b.candidate_skill_ref
    config = ref.get("skill_download_config", {})
    if (
        c.skill_id != b.skill_id
        or c.candidate_repo != owner.git_repo_id
        or c.candidate_snapshot_id != target.snapshot_id
        or any(
            config.get(k) != getattr(c, k)
            for k in ("candidate_tag", "candidate_commit", "candidate_repo", "package_root")
        )
        or not (
            ref.get("generic_skill_sha256") == b.s8b_generic_skill_sha256 == c.generic_skill_sha256
            and ref.get("enterprise_bundle_sha256")
            == b.s8b_enterprise_bundle_sha256
            == c.enterprise_bundle_sha256
        )
    ):
        raise ConflictError("Candidate differs from verified S8b evidence")
    approved = set(c.proposal_ids)
    if (
        not approved
        or len(approved) != len(c.proposal_ids)
        or (
            row
            and (
                approved != set(row.proposal_ids)
                or row.skill_id != c.skill_id
                or row.target_snapshot_id != c.candidate_snapshot_id
                or row.target_skill_version != c.candidate_tag
                or row.target_generic_skill_sha256 != c.generic_skill_sha256
                or row.target_enterprise_bundle_sha256 != c.enterprise_bundle_sha256
                or row.expected_old_snapshot_id != b.baseline_snapshot_id
                or row.expected_old_skill_version != baseline(b)
            )
        )
    ):
        raise ConflictError("Release does not match approved candidate")
    digest = b.baseline_skill_ref.get("enterprise_bundle_sha256")
    if recheck:
        assert row
        proof = receipt(row)
        if (
            c.model_dump() != proof["candidate"]
            or digest != proof["pre"]["enterprise_bundle_sha256"]
            or b.s8b_receipt_id != proof.get("s8b_receipt_id", b.s8b_receipt_id)
        ):
            raise ConflictError("Current evidence differs from the frozen release")
    else:
        if (
            live is None
            or live.in_flight
            or live.active_version != baseline(b)
            or live.active_enterprise_bundle_sha256 != digest
            or active(db) != b.baseline_snapshot_id
        ):
            raise ConflictError("Live Skill, digest, in-flight state or KB differs from baseline")
        if (
            live.active_version == c.candidate_tag
            and live.active_enterprise_bundle_sha256 == c.enterprise_bundle_sha256
            and active(db) == target.snapshot_id
        ):
            raise ConflictError("No switch required")
    if row:
        with svc.kb.git.open_worktree(c.candidate_repo, c.candidate_commit) as tree:
            check_tree_path(tree, owner.skill_dir)
            check_tree_path(tree, c.package_root)
            if (
                compute_tree_digest(tree / owner.skill_dir, packaged=False)
                != c.generic_skill_sha256
                or compute_tree_digest(tree / c.package_root, packaged=True)
                != c.enterprise_bundle_sha256
            ):
                raise ConflictError("Tagged Skill does not reproduce both S8b digests")
        enterprise = None
        if owner.enterprise_repo_id:
            enterprise = svc.kb.git.verified_enterprise_commit(
                c.candidate_repo,
                c.candidate_commit,
                owner.enterprise_repo_id,
                owner.verified_enterprise_ref or "refs/bwd/seed",
                skill_id=owner.skill_id,
                skill_dir=owner.skill_dir,
            )
        target_refs = dict(verified_ref=c.candidate_commit, verified_enterprise_ref=enterprise)
        if recheck:
            if target_refs != receipt(row)["target_refs"]:
                raise ConflictError("Candidate baseline refs changed")
            return
        freeze(
            row,
            digest,
            platform_a_name=owner.platform_a_name,
            skill_repository=repository(owner),
            previous_refs=refs(owner),
            target_refs=target_refs,
            s8b_receipt_id=b.s8b_receipt_id,
            candidate=c.model_dump(),
            idempotency_key=row.release_id,
        )


def revalidate(db: Session, svc: Services, who: TrustedCallerIdentity, row: Release) -> None:
    if not row.batch_run_id:
        raise ConflictError("Missing standard batch")
    batch = svc.evaluation.refresh_batch(db, row.batch_run_id)
    verify(db, svc, who, batch, row, recheck=True)


def history(db: Session, key: str | None, *, kb: bool = False) -> list[Release]:
    query = select(Release).where(Release.status == "completed", Release.activated_at.is_not(None))
    if not kb:
        query = query.where(Release.skill_id == key)
    result = db.scalars(query.order_by(Release.activated_at.desc(), Release.release_id.desc()))
    return [r for r in result if not kb or (r.precondition_receipt_json or {}).get("kb_changed")]


def rollback_plan(
    db: Session,
    who: TrustedCallerIdentity,
    source: Release,
    request: Rollback,
) -> Release:
    rollback_kb = request.rollback_kb
    pure = source.skill_id is None
    chain = history(db, source.skill_id, kb=pure)
    if source.release_kind == "rollback" or len(chain) < 2 or chain[0] != source:
        raise ConflictError("Rollback requires the latest release and an effective predecessor")
    prior = chain[1]
    proof = receipt(source)
    if (
        proof.get("pre", {}).get("snapshot_id") != source.expected_old_snapshot_id
        or proof.get("post", {}).get("snapshot_id") != source.target_snapshot_id
    ):
        raise ConflictError("Missing frozen KB coordinates")
    old = source.expected_old_snapshot_id
    expected = source.target_snapshot_id
    if pure:
        if not old or old != prior.target_snapshot_id or rollback_kb is False:
            raise ConflictError("No matching global KB predecessor")
        preserve = False
    else:
        pre = proof.get("pre", {})
        post = proof["post"]
        # The source froze the refs on both sides. A legacy predecessor may
        # only have refs, but must never contradict a recorded repository.
        identity = proof.get("skill_repository")
        if not identity or receipt(prior).get("skill_repository", identity) != identity:
            raise ConflictError("Missing or inconsistent Skill repository history")
        if (
            not source.target_skill_version
            or not source.target_enterprise_bundle_sha256
            or source.target_skill_version != post.get("skill_version")
            or source.target_enterprise_bundle_sha256 != post.get("enterprise_bundle_sha256")
            or not prior.target_skill_version
            or not prior.target_enterprise_bundle_sha256
            or prior.target_skill_version != source.expected_old_skill_version
            or prior.target_skill_version != pre.get("skill_version")
            or prior.target_enterprise_bundle_sha256 != pre.get("enterprise_bundle_sha256")
            or receipt(prior).get("target_refs") != proof.get("previous_refs")
            or not proof.get("previous_refs")
        ):
            raise ConflictError("Skill predecessor disagrees with frozen pre-state")
        # Plan from committed release history. The first live comparison
        # happens after the partial unique index has excluded other writers.
        latest = next(iter(history(db, None, kb=True)), None)
        if (
            latest
            and latest.activated_at
            and source.activated_at
            and latest.activated_at > source.activated_at
        ):
            expected = latest.target_snapshot_id
        advanced = expected != source.target_snapshot_id
        preserve = advanced or (rollback_kb is False and old != expected)
        if (advanced and rollback_kb is True) or (preserve and request.kb_compatible is not True):
            raise ConflictError("Confirm compatibility before retaining the current KB")
    if request.expected_snapshot_id is not None or request.kb_compatible:
        if not request.expected_snapshot_id or request.expected_snapshot_id != expected:
            raise ConflictError("KB snapshot changed or missing. Confirm compatibility again.")
    target = expected if preserve else old
    snapshot(db, target)
    row = new(
        who,
        "rollback",
        skill_id=source.skill_id,
        rolled_back_to_release_id=prior.release_id,
        proposal_ids=source.proposal_ids if not pure else [],
        expected_old_snapshot_id=expected,
        target_snapshot_id=target,
        expected_old_skill_version=source.target_skill_version,
        target_skill_version=prior.target_skill_version if not pure else None,
        target_enterprise_bundle_sha256=prior.target_enterprise_bundle_sha256 if not pure else None,
        target_generic_skill_sha256=prior.target_generic_skill_sha256 if not pure else None,
    )
    freeze(
        row,
        source.target_enterprise_bundle_sha256,
        reverted_release_id=source.release_id,
        kb_preserved=preserve,
        platform_a_name=proof.get("platform_a_name"),
        previous_refs=proof.get("target_refs"),
        target_refs=proof.get("previous_refs"),
        **({} if pure else {"skill_repository": proof["skill_repository"]}),
    )
    return row

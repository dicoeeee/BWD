"""Manual transitions, receipt-owned release state and production share observation."""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import latest_gate_statuses
from bwd.kernel.enums import PatternStatus, ProposalStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import ImprovementProposal, ProblemPattern, Release, S8CheckReceipt

from . import facts
from .patterns import WEEK, grouped
from .views import Patch, monday, week_of

_MANUAL = {
    "emerging": {"proposed"},
    "persistent": {"proposed", "ignored"},
    "rising": {"proposed"},
    "proposed": {"persistent"},
    "not_improved": {"proposed"},
    "regressed": {"proposed"},
    "ignored": {"persistent"},
}


def patch(db: Session, key: str, change: Patch) -> ProblemPattern:
    p = db.get(ProblemPattern, key)
    if p is None:
        raise NotFoundError("Unknown pattern")
    if change.status is not None:
        if (
            change.status == PatternStatus.RELEASED_OBSERVING
            or p.merged_into_pattern_id
            or change.status not in _MANUAL.get(p.status, set())
        ):
            raise ConflictError("Manual pattern transition is not permitted")
        p.status = change.status
    if change.title:
        p.title = change.title
    return p


def _receipt(
    db: Session, release_id: str, proposal_ids: list[str]
) -> tuple[Release, list[ImprovementProposal]]:
    release = db.get(Release, release_id)
    ids = set(proposal_ids)
    if (
        release is None
        or release.release_kind != "standard"
        or not ids.issubset(release.proposal_ids)
    ):
        raise ConflictError("Release does not own these proposals")
    proposals = list(
        db.scalars(
            select(ImprovementProposal)
            .where(ImprovementProposal.proposal_id.in_(ids))
            .with_for_update()
        )
    )
    if len(proposals) != len(ids):
        raise ConflictError("Missing proposal on release receipt")
    return release, proposals


def mark(db: Session, release_id: str, proposal_ids: list[str], activated_at: datetime) -> None:
    release, proposals = _receipt(db, release_id, proposal_ids)
    if (
        release.status != "completed"
        or release.activated_at is None
        or release.activated_at != activated_at
    ):
        raise ConflictError("Expected a completed release and its recorded activation time")
    for proposal in proposals:
        proposal.status = "released"
        p = db.get(ProblemPattern, proposal.pattern_id) if proposal.pattern_id else None
        if p and p.linked_release_id != release_id:
            if p.observation_started_at and p.observation_started_at >= activated_at:
                continue
            if p.status not in ("proposed", "released_observing"):
                raise ConflictError("Pattern has no proposal awaiting release")
            p.status = "released_observing"
            p.linked_release_id, p.observation_started_at = release_id, activated_at


def revert(db: Session, release_id: str, proposal_ids: list[str], target: ProposalStatus) -> None:
    if target == ProposalStatus.RELEASED:
        raise ConflictError("Rollback must restore a pre-release proposal status")
    release, proposals = _receipt(db, release_id, proposal_ids)
    # A proposal can itself be reissued, independently of a newer proposal for the same pattern.
    reissued: set[str] = set()
    if release.activated_at is not None:
        newer = select(Release.proposal_ids).where(
            Release.release_id != release_id,
            Release.release_kind == "standard",
            Release.status == "completed",
            Release.activated_at >= release.activated_at,
            Release.proposal_ids.overlap(proposal_ids),
        )
        for members in db.scalars(newer):
            reissued.update(members)
    # Collect every affected member before clearing a shared pattern's release binding.
    affected: dict[str, ProblemPattern] = {}
    for proposal in proposals:
        if proposal.proposal_id in reissued:
            continue
        if proposal.status == ProposalStatus.RELEASED:
            proposal.status = target
        if proposal.pattern_id:
            p = db.get(ProblemPattern, proposal.pattern_id)
            if p is not None and p.linked_release_id == release_id:
                affected[p.pattern_id] = p
    for p in affected.values():
        p.status = "persistent" if target in ("rejected", "s8a_blocked") else "proposed"
        p.linked_release_id = p.observation_started_at = None


def proposal_outcomes(db: Session, patterns: dict[str, ProblemPattern]) -> None:
    proposed = [
        key
        for key, p in patterns.items()
        if p.status == "proposed" and not p.merged_into_pattern_id
    ]
    if not proposed:
        return
    latest = db.scalars(
        select(ImprovementProposal)
        .where(ImprovementProposal.pattern_id.in_(proposed))
        .ext(distinct_on(ImprovementProposal.pattern_id))
        .order_by(
            ImprovementProposal.pattern_id,
            ImprovementProposal.week_key.desc(),
            ImprovementProposal.created_at.desc(),
            ImprovementProposal.proposal_id.desc(),
        )
    )
    verified = {}
    for proposal in latest:
        if proposal.pattern_id is None:
            continue
        p = patterns[proposal.pattern_id]
        if proposal.status in ("rejected", "s8a_blocked"):
            p.status = "persistent"
        elif proposal.status == "s8b_verified":
            verified[proposal.proposal_id] = p
    if not verified:
        return
    receipts = list(
        db.scalars(
            select(S8CheckReceipt)
            .where(S8CheckReceipt.stage == "s8b")
            .order_by(S8CheckReceipt.created_at.desc(), S8CheckReceipt.receipt_id.desc())
        )
    )
    gates = latest_gate_statuses(db, [r.receipt_id for r in receipts])
    for r in receipts:
        for proposal_id in r.check_summary_json.get("proposal_ids", []):
            affected = verified.pop(proposal_id, None)
            if affected is not None and gates.get(r.receipt_id) == "BLOCK":
                affected.status = "persistent"


def observe(
    db: Session,
    patterns: dict[str, ProblemPattern],
    end: datetime,
    weeks: int,
    drop_ratio: float,
    rebound_ratio: float,
) -> None:
    span = timedelta(weeks=weeks)
    # Patterns from the same release share the same denominator and observation window.
    cohorts: dict[tuple[datetime, datetime], tuple[int, dict[str, int]]] = {}

    def share(key: str, start: datetime, stop: datetime) -> float | None:
        interval = (start, stop)
        if interval not in cohorts:
            rows = [f for f in facts.load(db, facts.task_ids(start, stop)) if not f.excluded]
            cohorts[interval] = len(rows), {k: len(v) for k, v in grouped(patterns, rows).items()}
        total, counts = cohorts[interval]
        return counts.get(key, 0) / total if total else None

    for key, p in patterns.items():
        start = p.observation_started_at
        if (
            p.merged_into_pattern_id
            or p.status not in ("resolved", "released_observing")
            or not start
            or end < start + span
        ):
            continue
        baseline = share(key, start - span, start)
        if not baseline:
            continue
        # Replay the first complete observation period with exposure. A delayed run can
        # observe both resolution and a later rebound, exactly as separate weekly runs would.
        observation_end = start + span
        after = None
        while observation_end <= min(end, start + 4 * WEEK):
            after = share(key, start, observation_end)
            if after is not None:
                break
            observation_end += WEEK
        if after is None:
            continue
        if p.status == "released_observing":
            p.status = "resolved" if after <= baseline * drop_ratio else "not_improved"
        if p.status == "resolved":
            # Weekly runs end at Monday 00:00 UTC, including for midweek activations.
            week = monday(week_of(observation_end))
            if week < observation_end:
                week += WEEK
            while week + WEEK <= end:
                rebound = share(key, week, week + WEEK)
                if rebound is not None and rebound >= baseline * rebound_ratio:
                    p.status = "regressed"
                    break
                week += WEEK

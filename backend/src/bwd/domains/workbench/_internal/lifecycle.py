"""Manual transitions, receipt-owned release state and production share observation."""

from datetime import datetime, timedelta

from sqlalchemy import Text, cast, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, load_only

from bwd.domains.evaluation.facade import latest_gate_statuses
from bwd.kernel.enums import PatternStatus, ProposalStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import ImprovementProposal, ProblemPattern, Release, S8CheckReceipt

from . import facts
from .patterns import WEEK, grouped, library, merge_path, survivor
from .views import Patch, monday, week_of

OBSERVATION = ("released_observing", "resolved")
_FAILED = ("rejected", "s8a_blocked")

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


def merge(patterns: dict[str, ProblemPattern], source: str, target: str) -> ProblemPattern:
    old = survivor(patterns, source)
    path = merge_path(patterns, target)
    final = path[-1]
    if source in path:
        raise ConflictError("A merge cannot point back to its source")
    if old == final:
        return patterns[final]
    if old != source:
        raise ConflictError("Source already merged into a different pattern")
    src, dest = patterns[source], patterns[final]
    src.merged_into_pattern_id = final
    if src.status == "proposed" and dest.status not in (*OBSERVATION, "ignored"):
        dest.status = "proposed"

    # The status and clock both belong to the selected release receipt.
    start = src.observation_started_at
    if src.status in OBSERVATION and src.linked_release_id and start is not None:
        same_release_resolved = (
            src.linked_release_id == dest.linked_release_id
            and src.status == "resolved"
            and dest.status == "released_observing"
        )
        if (
            dest.observation_started_at is None
            or start > dest.observation_started_at
            or (start == dest.observation_started_at and same_release_resolved)
        ):
            dest.status = src.status
            dest.linked_release_id, dest.observation_started_at = src.linked_release_id, start
    return dest


def _receipt(
    db: Session, release_id: str, proposal_ids: list[str]
) -> tuple[Release, list[ImprovementProposal]]:
    release = db.get(Release, release_id)
    ids = set(proposal_ids)
    if (
        release is None
        or release.skill_id is None
        or release.release_kind != "standard"
        or not ids.issubset(release.proposal_ids)
    ):
        raise ConflictError("Release does not own these proposals")
    proposals = list(
        db.scalars(
            select(ImprovementProposal)
            .where(
                ImprovementProposal.proposal_id.in_(ids),
                ImprovementProposal.skill_id == release.skill_id,
            )
            .with_for_update()
        )
    )
    if len(proposals) != len(ids):
        raise ConflictError("Missing proposal on release receipt")
    return release, proposals


def _receivable(p: ProblemPattern) -> None:
    # A merged family may inherit a resolved release alongside a pending candidate.
    supersedes = p.status == "resolved" and p.linked_release_id and p.observation_started_at
    if p.status not in ("proposed", "released_observing") and not supersedes:
        raise ConflictError("Pattern has no proposal awaiting release")


def release_proposals(
    db: Session, skill_id: str, ids: list[str], *, lock: bool
) -> list[ImprovementProposal]:
    """Resolve the same merged owners as mark, under the workbench writer lock on POST."""
    if lock:
        facts.write_lock(db)
    patterns = library(db, skill_id)
    proposals = []
    for key in sorted(ids):
        p = db.get(ImprovementProposal, key, with_for_update=lock, populate_existing=True)
        if (
            not p
            or p.status != "s8b_verified"
            or p.skill_id != skill_id
            or p.recommended_eval_tags.get("approved_s8a_receipt_id") != p.s8a_receipt_id
        ):
            raise ConflictError("Missing current approval for a bundled proposal")
        if p.pattern_id:
            _receivable(patterns[survivor(patterns, p.pattern_id)])
        proposals.append(p)
    return proposals


def mark(db: Session, release_id: str, proposal_ids: list[str], activated_at: datetime) -> None:
    release, proposals = _receipt(db, release_id, proposal_ids)
    if (
        release.status != "completed"
        or release.activated_at is None
        or release.activated_at != activated_at
    ):
        raise ConflictError("Expected a completed release and its recorded activation time")
    assert release.skill_id is not None  # Validated by _receipt.
    patterns = library(db, release.skill_id)
    for proposal in proposals:
        proposal.status = "released"
        p = patterns[survivor(patterns, proposal.pattern_id)] if proposal.pattern_id else None
        if p and p.linked_release_id != release_id:
            if p.observation_started_at and p.observation_started_at >= activated_at:
                continue
            _receivable(p)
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
            Release.skill_id == release.skill_id,
            Release.release_id != release_id,
            Release.release_kind == "standard",
            Release.status == "completed",
            Release.activated_at >= release.activated_at,
            Release.proposal_ids.overlap(proposal_ids),
        )
        for members in db.scalars(newer):
            reissued.update(members)
    families = set()
    assert release.skill_id is not None  # Validated by _receipt.
    patterns = library(db, release.skill_id)
    for proposal in proposals:
        if proposal.proposal_id in reissued:
            continue
        if proposal.status == ProposalStatus.RELEASED:
            proposal.status = target
        if proposal.pattern_id:
            families.add(survivor(patterns, proposal.pattern_id))
    # Intermediate survivors can also carry this receipt after a chain of soft merges.
    owners = {
        key: owner
        for key, p in patterns.items()
        if p.linked_release_id == release_id and (owner := survivor(patterns, key)) in families
    }
    outcomes = _family_outcomes(db, patterns, set(owners.values()))
    for key, owner in owners.items():
        p = patterns[key]
        p.status = outcomes[owner]
        p.linked_release_id = p.observation_started_at = None
    for owner, status in outcomes.items():
        p = patterns[owner]
        if not p.linked_release_id and p.status not in (*OBSERVATION, "ignored"):
            p.status = status


def _blocked_candidates(db: Session, verified: set[str], skill_id: str) -> set[str]:
    if not verified:
        return set()
    members = S8CheckReceipt.check_summary_json["proposal_ids"]
    receipts = db.scalars(
        select(S8CheckReceipt)
        .options(load_only(S8CheckReceipt.check_summary_json))
        .where(
            S8CheckReceipt.skill_id == skill_id,
            S8CheckReceipt.stage == "s8b",
            S8CheckReceipt.blocking_error.is_(None),
            members.has_any(cast(sorted(verified), ARRAY(Text))),
        )
        .order_by(S8CheckReceipt.created_at.desc(), S8CheckReceipt.receipt_id.desc())
    )
    # A proposal can be reverified after rollback. Only its newest completed S8b owns the gate.
    latest: dict[str, str] = {}
    for receipt in receipts:
        for key in receipt.check_summary_json["proposal_ids"]:
            if key in verified:
                latest.setdefault(key, receipt.receipt_id)
    gates = latest_gate_statuses(db, sorted(set(latest.values())), skill_id)
    return {key for key, receipt in latest.items() if gates.get(receipt) == "BLOCK"}


def _family_outcomes(
    db: Session, patterns: dict[str, ProblemPattern], targets: set[str]
) -> dict[str, str]:
    """A viable sibling keeps its survivor proposed. Families without proposals have no outcome."""
    if not targets:
        return {}
    owners = {key: root for key in patterns if (root := survivor(patterns, key)) in targets}
    skill_id = patterns[next(iter(targets))].skill_id
    p = ImprovementProposal
    proposals = db.execute(
        select(p.pattern_id, p.proposal_id, p.status).where(
            p.skill_id == skill_id, p.pattern_id.in_(owners), p.status != "released"
        )
    ).all()
    blocked = _blocked_candidates(
        db, {key for _, key, status in proposals if status == "s8b_verified"}, skill_id
    )
    outcomes: dict[str, str] = {}
    for pattern_id, key, status in proposals:
        if pattern_id is None:
            continue
        owner = owners[pattern_id]
        if status in _FAILED or key in blocked:
            outcomes.setdefault(owner, "persistent")
        else:
            outcomes[owner] = "proposed"
    return outcomes


def reflect_status(db: Session, proposal: ImprovementProposal) -> None:
    if proposal.pattern_id:
        patterns = library(db, proposal.skill_id)
        owner = survivor(patterns, proposal.pattern_id)
        if patterns[owner].status not in OBSERVATION:
            patterns[owner].status = _family_outcomes(db, patterns, {owner})[owner]


def proposal_outcomes(db: Session, patterns: dict[str, ProblemPattern]) -> None:
    targets = {
        key
        for key, p in patterns.items()
        if not p.merged_into_pattern_id and p.status not in (*OBSERVATION, "ignored")
    }
    for key, status in _family_outcomes(db, patterns, targets).items():
        if status == "proposed" or patterns[key].status == "proposed":
            patterns[key].status = status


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
            rows = [
                f
                for f in facts.load(
                    db, facts.task_ids(start, stop, skill_id=patterns[key].skill_id)
                )
                if not f.excluded
            ]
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

from uuid import uuid4

import pytest
from seed_fixtures import configure_seed_copy
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from test_demo_seed import run_seed
from workbench_fixtures import WEEK, card, pattern, task

from bwd.apps.bootstrap import build_workbench
from bwd.kernel.models import AttributionCard, ProblemPattern, SyncCursor
from bwd.kernel.settings import Settings


@pytest.fixture
def history_repos(tmp_path, monkeypatch):
    # Both W47 and W48 include the full scenario cycle, retaining initial and derived memberships.
    return configure_seed_copy(tmp_path, monkeypatch, weekly_volume=[0, 0, 0, 16, 16])


@pytest.mark.parametrize("ordinary_seed", [False, True])
def test_reset_removes_demo_analysis_and_restores_only_seed_catalog_memberships(
    demo_targets, history_repos, ordinary_seed
):
    engine, _, _ = demo_targets

    def seed(*args):
        result = run_seed(history_repos, *args)
        assert result.returncode == 0, result.stderr

    def catalog(db):
        return set(db.scalars(select(ProblemPattern.pattern_id)))

    def links(db, keys):
        return dict(
            db.execute(
                select(AttributionCard.healing_task_id, AttributionCard.pattern_id).where(
                    AttributionCard.healing_task_id.in_(keys)
                )
            ).all()
        )

    seed()
    with Session(engine) as db:
        initial = catalog(db)
        assert len(initial) == 8
        keys = list(db.scalars(select(AttributionCard.healing_task_id)))
        original = links(db, keys)

    board = build_workbench(Settings(), engine=engine)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        derived = catalog(db) - initial
        assert len(derived) >= 2
        print(f"{WEEK}: {len(initial)} curated patterns, {len(derived)} derived patterns")
        # This generated pattern subsequently gains a non-demo member. Preserve its ownership.
        shared = sorted(derived)[0]
        pattern(db, "PAT-manual")
        task(db, "unrelated-production", fp="other", days=0)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "unrelated-production").pattern_id = shared
        analyzed = links(db, keys)
    if ordinary_seed:
        seed()
        with Session(engine) as db:
            assert catalog(db) == initial | derived | {"PAT-manual"}
            assert links(db, keys) == analyzed
    # A BA correction can detach the last member before an operator resets the catalog.
    orphan = sorted(derived - {shared})[0]
    with Session(engine) as db, db.begin():
        db.execute(
            update(AttributionCard)
            .where(AttributionCard.pattern_id == orphan)
            .values(pattern_id=None)
        )
    for _ in range(2):
        seed("--reset")
        with Session(engine) as db:
            assert catalog(db) == initial | {shared, "PAT-manual"}
            assert links(db, keys) == original
            assert card(db, "unrelated-production").pattern_id == shared
            assert db.get_one(SyncCursor, "workbench.analysis_week").cursor == WEEK


def test_demo_only_reset_restores_initial_counts_after_analysis_advances_past_fixture_weeks(
    demo_targets, history_repos
):
    engine, _, _ = demo_targets

    def snapshot():
        with Session(engine) as db:
            return db.execute(
                select(
                    ProblemPattern.pattern_id,
                    ProblemPattern.status,
                    ProblemPattern.occurrences_4w,
                    ProblemPattern.priority_score,
                ).order_by(ProblemPattern.pattern_id)
            ).all()

    seeded = run_seed(history_repos)
    assert seeded.returncode == 0, seeded.stderr
    original = snapshot()
    assert len(original) == 8 and any(count for _, _, count, _ in original)
    board = build_workbench(Settings(), engine=engine)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        # Replay the old random ID format on an actual generated family, after losing its members.
        old = db.scalars(
            select(ProblemPattern).where(ProblemPattern.pattern_id.not_in([r[0] for r in original]))
        ).first()
        assert old is not None
        db.execute(
            update(AttributionCard)
            .where(AttributionCard.pattern_id == old.pattern_id)
            .values(pattern_id=None)
        )
        old.pattern_id = "PAT-" + uuid4().hex
    board.run_week("2026-W52")
    reset = run_seed(history_repos, "--reset")
    assert reset.returncode == 0, reset.stderr
    assert snapshot() == original
    with Session(engine) as db:
        cursor = db.get(SyncCursor, "workbench.analysis_week")
        assert cursor is None or cursor.cursor is None

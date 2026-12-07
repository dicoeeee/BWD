from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from bwd.domains.kb._internal.ci_validator import Corpus
from bwd.domains.kb._internal.documents import META_ID, TypedEdge
from bwd.domains.kb.facade import AdmissionError, KnowledgeBase
from bwd.kernel.models import KbSnapshot, KbSnapshotBlob, SyncCursor

SHARED, ALPHA, BETA = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")


def changed_commit(repos, repo, title):
    repos.change(repo, "CASE-0001", title=title)
    return repos.commit(repo)


def history(engine, snapshot_ids):
    with Session(engine) as db:
        snapshots = db.execute(
            select(KbSnapshot.__table__)
            .where(KbSnapshot.snapshot_id.in_(snapshot_ids))
            .order_by(KbSnapshot.snapshot_id)
        ).all()
        members = db.execute(
            select(KbSnapshotBlob.__table__)
            .where(KbSnapshotBlob.snapshot_id.in_(snapshot_ids))
            .order_by(KbSnapshotBlob.snapshot_id, KbSnapshotBlob.repo_id, KbSnapshotBlob.file_path)
        ).all()
    return snapshots, members


def test_05_reused_ready_is_the_base_for_the_next_partial_build(kb, repos, engine):
    original_pins = dict(repos.heads)
    original = kb.build(original_pins)
    newer = kb.build({ALPHA: changed_commit(repos, ALPHA, "Alpha 更新")})
    ids = [original.snapshot_id, newer.snapshot_id]
    before = history(engine, ids)
    assert kb.build({ALPHA: original_pins[ALPHA]}) == original

    # A failed request after the confirmed rollback must not advance the base.
    repos.change(ALPHA, "CASE-0001", category="unknown")
    with pytest.raises(AdmissionError):
        kb.build({ALPHA: repos.commit(ALPHA)})
    beta_pin = changed_commit(repos, BETA, "Beta 更新")
    next_worker = KnowledgeBase(engine, repos.host, tuple(repos.heads))
    result = next_worker.build({BETA: beta_pin})
    assert {r: pin.commit_sha for r, pin in result.repo_commits.items()} == {
        **original_pins,
        BETA: beta_pin,
    }
    assert result.parent_snapshot_id == original.snapshot_id
    assert next_worker.build({**original_pins, BETA: beta_pin}) == result
    assert history(engine, ids) == before


def test_05_concurrent_cached_pins_confirm_both_repository_updates(kb, repos, engine):
    # Materialize all four combinations. Either serialization must reuse two ready rows.
    old = dict(repos.heads)
    a0b0 = kb.build(old)
    beta_pin = changed_commit(repos, BETA, "Beta 一")
    a0b1 = kb.build({BETA: beta_pin})
    a1b1 = kb.build({ALPHA: changed_commit(repos, ALPHA, "Alpha 一")})
    a1b0 = kb.build({BETA: old[BETA]})
    ids = [s.snapshot_id for s in (a0b0, a0b1, a1b1, a1b0)]
    before = history(engine, ids)
    start = Barrier(2)

    def pin(change):
        worker = KnowledgeBase(engine, repos.host, tuple(old))
        start.wait(timeout=10)
        return worker.build(change).snapshot_id

    with ThreadPoolExecutor(2) as pool:
        alpha, beta = pool.map(pin, ({ALPHA: old[ALPHA]}, {BETA: beta_pin}))
    assert (alpha, beta) in (
        (a0b0.snapshot_id, a0b1.snapshot_id),  # Alpha acquired the compose lock first
        (a0b1.snapshot_id, a1b1.snapshot_id),  # Beta acquired it first
    )
    assert kb.build({SHARED: old[SHARED]}) == a0b1
    next_beta = kb.build({BETA: changed_commit(repos, BETA, "Beta 二")})
    assert next_beta.parent_snapshot_id == a0b1.snapshot_id
    assert next_beta.repo_commits[ALPHA].commit_sha == old[ALPHA]
    assert history(engine, ids) == before


def test_05_first_partial_build_inherits_existing_ready_history_without_a_cursor(kb, repos, engine):
    first = kb.build(repos.heads)
    newer = kb.build({ALPHA: changed_commit(repos, ALPHA, "已构建的 Alpha")})
    # Simulate a database built before the composition cursor existed.
    with engine.begin() as conn:
        conn.execute(delete(SyncCursor).where(SyncCursor.job_name == "kb.compose"))
    changed_commit(repos, ALPHA, "尚未构建的 Alpha")
    next_beta = kb.build({BETA: changed_commit(repos, BETA, "新 Beta")})
    assert next_beta.parent_snapshot_id == newer.snapshot_id
    assert next_beta.repo_commits[ALPHA] == newer.repo_commits[ALPHA]
    assert next_beta.repo_commits[SHARED] == first.repo_commits[SHARED]


def build_legacy_reverse_link(kb, repos, monkeypatch):
    repos.links(
        ALPHA,
        [{"src_ref": "shared:CASE-0001", "edge_type": "CONFLICTS_WITH", "dst_ref": "CASE-0002"}],
        access_scope="internal-public",
    )
    repos.commit(ALPHA)
    current_edges = Corpus.validate_edges

    def legacy_edges(corpus, repo, member):
        # The earlier validator admitted this exact declaration with a case destination.
        if repo == ALPHA and member.node_id == META_ID:
            return [TypedEdge(member.fields.edges[0], "case")]
        return current_edges(corpus, repo, member)

    with monkeypatch.context() as legacy_rules:
        legacy_rules.setattr(Corpus, "validate_edges", legacy_edges)
        return kb.build(repos.heads)


@pytest.mark.anyio
async def test_legacy_ready_replays_but_current_admission_controls_reconfirmation(
    kb, repos, engine, client, monkeypatch
):
    good_pins = dict(repos.heads)
    good = kb.build(good_pins)
    legacy = build_legacy_reverse_link(kb, repos, monkeypatch)

    assert kb.build(good_pins) == good
    ids = (legacy.snapshot_id, good.snapshot_id)
    before = history(engine, ids)
    path = f"/api/v1/kb/items/{SHARED}/CASE-0001"
    query = {"snapshot_id": legacy.snapshot_id}
    replay = (await client.get(path, params=query)).json()
    assert any(
        e["src_ref"] == f"{SHARED}:CASE-0001"
        and e["dst_ref"] == f"{ALPHA}:CASE-0002"
        and e["edge_type"] == "CONFLICTS_WITH"
        for e in replay["graph"]["edges"]
    )
    for pins in ({ALPHA: repos.heads[ALPHA]}, dict(repos.heads)):
        response = await client.post(
            "/api/v1/kb/snapshots/build",
            json={"repo_commits": pins},
            headers={"x-bwd-user": "reviewer"},
        )
        assert response.status_code == 422 and response.json()["code"] == "KB_ADMISSION_FAILED"
        with Session(engine) as db:
            assert db.get_one(SyncCursor, "kb.compose").cursor == good.snapshot_id
    assert history(engine, ids) == before
    assert (await client.get(path, params=query)).json() == replay
    updated = kb.build({BETA: changed_commit(repos, BETA, "合法的 Beta 修订")})
    assert updated.parent_snapshot_id == good.snapshot_id
    assert updated.repo_commits[ALPHA].commit_sha == good_pins[ALPHA]
    assert kb.build({ALPHA: good_pins[ALPHA]}) == updated


@pytest.mark.parametrize("admissible", [True, False], ids=["valid-tip", "invalid-tip"])
def test_seed_bootstraps_missing_cursor_from_admissible_history(
    kb, repos, engine, monkeypatch, admissible
):
    fixture_pins = dict(repos.heads)
    fixture = kb.build(fixture_pins)
    if admissible:
        previous = kb.build({ALPHA: changed_commit(repos, ALPHA, "历史候选")})
    else:
        previous = build_legacy_reverse_link(kb, repos, monkeypatch)
    with engine.begin() as conn:
        conn.execute(delete(SyncCursor).where(SyncCursor.job_name == "kb.compose"))
    assert kb.build(fixture_pins, preserve_confirmed_base=True) == fixture
    expected = previous if admissible else fixture
    with Session(engine) as db:
        assert db.get_one(SyncCursor, "kb.compose").cursor == expected.snapshot_id
    next_beta = kb.build({BETA: changed_commit(repos, BETA, "Beta 修订")})
    assert next_beta.parent_snapshot_id == expected.snapshot_id
    assert next_beta.repo_commits[ALPHA] == expected.repo_commits[ALPHA]


def test_concurrent_seed_and_partial_build_preserve_the_confirmed_candidate(kb, repos, engine):
    fixture_pins = dict(repos.heads)
    fixture = kb.build(fixture_pins)
    alpha = kb.build({ALPHA: changed_commit(repos, ALPHA, "候选 Alpha")})
    beta_pin = changed_commit(repos, BETA, "候选 Beta")
    start = Barrier(2)

    def build(pins, preserve_base):
        start.wait(timeout=10)
        return kb.build(pins, preserve_confirmed_base=preserve_base)

    with ThreadPoolExecutor(2) as pool:
        seed = pool.submit(build, fixture_pins, True)
        beta = pool.submit(build, {BETA: beta_pin}, False)
        assert seed.result() == fixture
        combined = beta.result()
    assert combined.parent_snapshot_id == alpha.snapshot_id
    assert combined.repo_commits[ALPHA] == alpha.repo_commits[ALPHA]
    assert combined.repo_commits[BETA].commit_sha == beta_pin
    with Session(engine) as db:
        assert db.get_one(SyncCursor, "kb.compose").cursor == combined.snapshot_id

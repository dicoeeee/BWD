from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import checked, manual
from sqlalchemy import update
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, task

from bwd.apps import bootstrap
from bwd.apps.worker.main import run_discussion
from bwd.kernel.models import KbSnapshot
from bwd.kernel.settings import Settings

__all__ = ["reviewer", "s8_repos"]


def test_revoked_relation_file_hides_warning_and_answers_when_both_endpoints_stay_published(
    reviewer, s8_repos, board, engine, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    cfg = Settings(discussion_dir=tmp_path)
    kb = bootstrap.build_kb(cfg, engine=engine)
    runner = bootstrap.build_discussion_runner(cfg, engine=engine)

    def publish():
        snapshot = kb.build(s8_repos.heads)
        with Session(engine) as db, db.begin():
            db.execute(update(KbSnapshot).values(is_active_release=False))
            db.get_one(KbSnapshot, snapshot.snapshot_id).is_active_release = True
        return snapshot.snapshot_id

    original = publish()
    with Session(engine) as db, db.begin():
        task(db, "private-relation")
    board.run_week(WEEK)
    with Session(engine) as db:
        source = card(db, "private-relation").card_id
    p = checked(manual(reviewer, s8_repos, evidence_card_ids=[source]))
    path = API + "/discussions/proposal/" + p["proposal_id"]
    query = {"skill_id": p["skill_id"]}

    def view():
        return checked(reviewer.get(path, params=query))

    def ask(ident, snapshot=None):
        body = {
            "kind": "question",
            "client_id": ident,
            "text": "核实相互冲突的依据",
            "expected_version": view()["evidence_version"],
        }
        if snapshot:
            body["knowledge"] = [
                {
                    "snapshot_id": snapshot,
                    "node_ref": "bwd-kb-alpha:KNW-0001",
                    "product": "alpha",
                    "project": "core",
                }
            ]
        return reviewer.post(path + "/turns", params=query, json=body)

    first = checked(ask("original", original))
    assert "CONFLICTS_WITH" in first["references"][0]["text"]
    thread = view()["discussion_id"]
    runner.run(thread)
    checked(ask("derived"))
    runner.run(thread)
    assert [r["state"] for r in view()["turns"]] == ["completed", "completed"]
    edges = [{"src_ref": "KNW-0001", "edge_type": "CONFLICTS_WITH", "dst_ref": "KNW-0002"}]
    s8_repos.links("bwd-kb-alpha", edges, ai_access=False)
    s8_repos.commit("bwd-kb-alpha")
    active = publish()
    assert view()["turns"] == [] and view()["discussion_id"] is None
    assert ask("old-citation", original).status_code == 404
    new = checked(ask("fresh-citation", active))
    assert "CONFLICTS_WITH" not in new["references"][0]["text"]

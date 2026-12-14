import pytest
from fastapi.testclient import TestClient
from kb_fixtures import ALPHA, kb, repos
from skill_fixtures import DEFAULT, definition
from sqlalchemy.orm import Session
from workbench_fixtures import WEEK, RecordingAgent, card, pattern, task

from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.domains.workbench.facade import Workbench
from bwd.kernel.models import ProblemPattern, Skill

__all__ = ["kb", "repos"]


@pytest.fixture
def title(kb, repos, monkeypatch):
    repos.change(ALPHA, "CASE-0001", pattern_id="PAT-ALIAS", access_scope="internal-public")
    snapshot = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    monkeypatch.setattr(bootstrap, "build_kb", lambda settings: kb)
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:

        def read(project="core", user="reviewer"):
            response = client.post(
                "/api/v1/kb/tools/graph",
                json={
                    "product": "alpha",
                    "project": project,
                    "snapshot_id": snapshot,
                    "run_id": "graph",
                    "failure_object_key": "x",
                    "node_ref": ALPHA + ":CASE-0001",
                },
                headers={"x-bwd-user": user},
            )
            assert response.status_code == 200, response.text
            return next(
                n["title"] for n in response.json()["nodes"] if n["node_ref"] == "pat:PAT-ALIAS"
            )

        yield read


@pytest.mark.parametrize("skill", [DEFAULT, "other"])
def test_graph_visible_survivor_and_hidden_skill(engine, title, skill):
    with Session(engine) as db, db.begin():
        if skill != DEFAULT:
            db.add(Skill(**definition(skill)))
            db.flush()
        root = pattern(db, "PAT-ROOT")
        root.skill_id = skill
        root.title = "current title"
        db.flush()
        alias = pattern(db, "PAT-ALIAS")
        alias.title = "old title"
        alias.skill_id = skill
        alias.merged_into_pattern_id = root.pattern_id
    assert title() == "current title"
    with Session(engine) as db, db.begin():
        db.get_one(Skill, skill).access_scope = "project:alpha/core"
    assert title("web") == "PAT-ALIAS"
    assert title(user="alpha") == "current title"
    with Session(engine) as db, db.begin():
        db.get_one(Skill, skill).access_scope = "product:beta"
    assert title() == "PAT-ALIAS"


@pytest.mark.parametrize("product,project", [("beta", "core"), ("alpha", "web")])
def test_narrowed_caller_cannot_read_another_family_members_evidence(
    engine, title, storage, product, project
):
    with Session(engine) as db, db.begin():
        task(db, "private", product=product, project=project)
    Workbench(engine, RecordingAgent(), storage).run_week(WEEK)
    with Session(engine) as db, db.begin():
        root = pattern(db, "PAT-ROOT")
        root.title = "private title"
        db.flush()
        alias = pattern(db, "PAT-ALIAS")
        alias.title = "private alias"
        alias.merged_into_pattern_id = root.pattern_id
        db.flush()
        card(db, "private").pattern_id = root.pattern_id
    assert title() == "PAT-ALIAS"
    assert title(user="alpha") == "PAT-ALIAS"
    with Session(engine) as db, db.begin():
        db.get_one(ProblemPattern, "PAT-ALIAS").merged_into_pattern_id = None
    assert title() == "private alias"

from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, pattern, task

from bwd.kernel.models import ProblemPattern


def test_anti_03_soft_merge_keeps_original_kb_anchor_and_live_title(
    graph_http,
    board,
    engine,
    kb,
    repos,
):
    repo = "bwd-kb-alpha"
    repos.change(repo, "CASE-0001", pattern_id="PAT-002", access_scope="internal-public")
    snapshot = kb.build({repo: repos.commit(repo)}).snapshot_id
    with Session(engine) as db, db.begin():
        for n, fp in [(1, "survivor"), (2, "original"), (3, "later")]:
            pattern(db, f"PAT-00{n}", fp=fp)
        task(db, "first", fp="original")
    board.run_week(WEEK)

    def graph(run):
        response = graph_http.post(
            "/api/v1/kb/tools/graph",
            json={
                "product": "alpha",
                "snapshot_id": snapshot,
                "run_id": run,
                "failure_object_key": "x",
                "node_ref": repo + ":CASE-0001",
                "hops": 1,
            },
        )
        assert response.status_code == 200
        return response.json()

    def merge(a, b):
        return graph_http.post(
            API + "/patterns/merge", json={"source_pattern_id": a, "target_pattern_id": b}
        )

    old = graph("before")
    assert "pat:PAT-002" in {node["node_ref"] for node in old["nodes"]}
    assert merge("PAT-002", "PAT-002").status_code == 409
    for _ in range(2):
        assert merge("PAT-002", "PAT-001").status_code == 200
    assert merge("PAT-001", "PAT-002").status_code == 409
    assert graph_http.patch(API + "/patterns/PAT-002", json={"title": "已复核的旧名称"}).is_success
    with Session(engine) as db, db.begin():
        task(db, "after", fp="original")
    board.run_week(WEEK)
    with Session(engine) as db:
        assert card(db, "after").pattern_id == "PAT-001"
        assert db.get_one(ProblemPattern, "PAT-001").occurrences_4w == 2
    assert merge("PAT-001", "PAT-003").is_success
    assert merge("PAT-003", "PAT-002").status_code == 409
    assert merge("PAT-001", "PAT-002").status_code == 409
    with Session(engine) as db, db.begin():
        task(db, "last", fp="original")
    board.run_week(WEEK)
    with Session(engine) as db:
        assert card(db, "last").pattern_id == "PAT-003"
        assert db.get_one(ProblemPattern, "PAT-003").occurrences_4w == 3
    replay = graph("after")
    assert replay["snapshot_id"] == old["snapshot_id"]
    assert replay["edges"] == old["edges"]
    nodes = {node["node_ref"]: node["title"] for node in replay["nodes"]}
    assert nodes.keys() == {node["node_ref"] for node in old["nodes"]}
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "PAT-002").title == "已复核的旧名称"
    assert nodes["pat:PAT-002"] == "PAT-003"

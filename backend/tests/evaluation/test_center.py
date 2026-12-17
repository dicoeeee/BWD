from eval_fixtures import sample
from gate_fixtures import gate_batch
from sqlalchemy.orm import Session

from bwd.apps.api.main import create_app
from bwd.kernel.enums import EvalFailureClass
from bwd.kernel.models.evaluation import EvalBatchManifest

__all__ = ["gate_batch"]
API = "/api/v1/eval"


def test_gate_report_schema():
    schemas = create_app().openapi()["components"]["schemas"]
    for name in ("BatchDetail", "BatchManifest"):
        field = schemas[name]["properties"]["gate_report_json"]
        assert {"$ref": "#/components/schemas/GateReport"} in field["anyOf"]
    assert "tag_slices" in schemas["GateReport"]["properties"]


def test_frozen_datasets(eval_client):
    http = eval_client
    assert http.get(API + "/datasets").json() == []
    body = sample("frozen", status="active").model_dump(mode="json")
    assert http.post(API + "/samples", json=body).is_success
    records = []
    for version in ("v1", "v2"):
        response = http.post(API + "/datasets/freeze", json={"dataset_version": version})
        assert response.is_success
        records.insert(0, response.json())
    assert http.get(API + "/datasets").json() == records
    preview = http.post(
        API + "/samples/query", json={"dataset_version": "v1", "is_standard_release": True}
    ).json()
    assert preview["applicable_count"] == preview["required_scoped_p0"] == 1
    assert preview["required_generic_p0"] == 0
    assert http.get(API + "/datasets").json() == records


def test_frozen_slices_follow_pairs_and_survive_legacy_refresh(gate_batch, migrated):
    b = gate_batch
    b.add(b.sample)
    b.start(repeats=3)
    b.change("baseline", idx=1, duration_sec=101)
    b.change("baseline", idx=2, duration_sec=103)
    b.change("candidate", idx=3, failure_class=EvalFailureClass("ENV_INFRA_ERROR"))
    first = b.report()
    data = first.model_dump(mode="json")["gate_report_json"]
    assert data["effective_pairs"] == 2
    rows = data.pop("tag_slices")
    assert {r["dimension"]: r["value"] for r in rows} == {
        "language": "java", "eval_category_code": "build/dependency", "difficulty": "medium",
        "sample_tier": "product", "sample_grade": "p1_core",
    }
    for row in rows:
        assert row["pairs"] == 2 and row["baseline"] == row["candidate"] == 1
        assert row["baseline_mean_sec"] == 102 and row["candidate_mean_sec"] == 500
    with Session(migrated) as db, db.begin():
        db.get_one(EvalBatchManifest, b.id).gate_report_json = data
    assert not b.domain.list_batches()[0].gate_report_json.tag_slices
    b.add(b.sample, language="cpp", difficulty="hard")
    after = b.report()
    assert after.gate_status == first.gate_status
    assert after.gate_report_json == first.gate_report_json
    b.change("baseline", idx=2, duration_sec=None)
    assert all(r.baseline_mean_sec is None for r in b.report().gate_report_json.tag_slices)

import json

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import checked
from skill_fixtures import DEFAULT, EVAL, MR, SKILLS, definition, exchange
from sqlalchemy.orm import Session
from test_tiered import add

from bwd.apps.api.main import create_app
from bwd.kernel.models import HealingTask, Skill, SkillBinding, SyncCursor


@pytest.fixture
def legacy_registry(engine):
    with Session(engine) as db, db.begin():
        db.add(Skill(**definition("old/skill", access_scope="product:beta")))
        db.add(Skill(**definition("resolve", platform_a_name="historical-resolver")))
        db.flush()
        db.add_all(
            [
                SkillBinding(
                    skill_id="old/skill",
                    binding_id="bindings",
                    entry_scenario=MR,
                    scope_level="product",
                    product_id="beta",
                ),
                SkillBinding(
                    skill_id=DEFAULT,
                    binding_id="old binding",
                    entry_scenario=MR,
                    scope_level="repo",
                    product_id="alpha",
                    project_id="core",
                    repo_id="other",
                ),
            ]
        )


@pytest.fixture
def client(demo_targets, s8_repos):
    with TestClient(
        create_app(), headers={"x-bwd-user": "reviewer"}, raise_server_exceptions=False
    ) as app:
        yield app


def test_visible_skill_list_and_binding_details_keep_historical_ids(
    client, legacy_registry, snapshot
):
    listing = client.get(SKILLS)
    assert {s["skill_id"] for s in checked(listing)} >= {DEFAULT, "old/skill", "resolve"}
    alpha = {"x-bwd-user": "alpha"}
    assert "old/skill" not in {s["skill_id"] for s in checked(client.get(SKILLS, headers=alpha))}
    details = checked(client.get(f"{SKILLS}/{DEFAULT}"))
    assert details["bindings"] == checked(client.get(f"{SKILLS}/{DEFAULT}/bindings"))
    assert any(b["binding_id"] == "old binding" for b in details["bindings"])
    snapshot("legacy-registry-list", exchange(listing))


def test_resolve_handles_unrelated_legacy_rows_and_keeps_matching_binding(
    client, legacy_registry, snapshot
):
    responses = [
        client.get(SKILLS + "/resolve", params={"entry_scenario": MR, "product_id": owner})
        for owner in ("alpha", "beta")
    ]
    assert [checked(r)["skill_id"] for r in responses] == [DEFAULT, "old/skill"]
    assert responses[1].json()["binding_id"] == "bindings"
    snapshot("legacy-registry-resolve", [exchange(r) for r in responses])


def test_preview_uses_the_valid_skills_samples_with_unrelated_invalid_ids(
    client, legacy_registry, snapshot
):
    add(client, "alpha-target")
    add(client, "beta-target", owner="beta")
    checked(client.post(EVAL + "/datasets/freeze", json={"dataset_version": "legacy-ids-ds"}))
    response = client.post(
        EVAL + "/samples/query",
        json={
            "dataset_version": "legacy-ids-ds",
            "skill_id": DEFAULT,
            "is_standard_release": True,
        },
    )
    assert [r["sample_id"] for r in checked(response)["deduped_samples"]] == ["alpha-target"]
    snapshot("legacy-registry-preview", exchange(response))


def test_default_collector_advances_cursor_past_unrelated_invalid_ids(
    collector, engine, storage, legacy_registry, snapshot
):
    assert collector.sync_ba() > 0
    with Session(engine) as db:
        row = db.get_one(HealingTask, "demo-alpha")
        cursor = db.get_one(SyncCursor, "collector.sync_ba").cursor
        assert (
            cursor and row.skill_id == DEFAULT and row.skill_resolution_source == "binding_resolved"
        )
        assert json.loads(storage.get_bytes(row.binding_snapshot_ref))["skill_id"] == DEFAULT
    assert collector.sync_ba() == 0
    with Session(engine) as db:
        assert db.get_one(SyncCursor, "collector.sync_ba").cursor == cursor
    snapshot(
        "legacy-registry-collector", {"skill_id": DEFAULT, "cursor": cursor, "replayed_tasks": 0}
    )


@pytest.mark.parametrize("key", ["resolve", "bindings", "new/id", "new id"])
def test_new_registry_writes_stay_strict_with_historical_ids(client, legacy_registry, key):
    result = client.post(SKILLS, json=definition(key, platform_a_name="new-platform-name"))
    binding = client.post(
        f"{SKILLS}/{DEFAULT}/bindings",
        json={
            "binding_id": key,
            "entry_scenario": MR,
            "scope_level": "global",
            "status": "inactive",
        },
    )
    assert (result.status_code, binding.status_code) == (422, 422)

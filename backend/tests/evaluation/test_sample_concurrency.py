"""Concurrent reviewers must not overwrite sample heads based on stale forms."""

from concurrent.futures import ThreadPoolExecutor

from eval_fixtures import sample

SAMPLES = "/api/v1/eval/samples"
CREATE = SAMPLES + "?create_only=true"
HEAD = SAMPLES + "/same"


def payload(**kw):
    return sample("same", **kw).model_dump(mode="json")


def sole(http):
    (row,) = http.get(SAMPLES).json()
    return row


def test_create_conflict_preserves_live_p0_and_checks_authorization_first(eval_client):
    http = eval_client
    current = http.post(SAMPLES, json=payload(status="active")).json()
    draft = payload(is_must_pass=False, lineage_id="another")
    assert http.post(CREATE, json=draft, headers={"X-BWD-User": "alpha"}).status_code == 403
    assert http.post(CREATE, json=draft).status_code == 409
    assert sole(http) == current
    assert current["sample_grade"] == "p0_must_pass" and current["status"] == "active"


def test_concurrent_creates_then_versioned_patches_have_one_winner(eval_client):
    http = eval_client
    with ThreadPoolExecutor(2) as pool:
        creates = list(
            pool.map(lambda lang: http.post(CREATE, json=payload(language=lang)), ["go", "java"])
        )
        assert sorted(r.status_code for r in creates) == [200, 409]
        assert sole(http) == next(r.json() for r in creates if r.status_code == 200)
        edits = list(
            pool.map(
                lambda name: http.patch(
                    HEAD,
                    json={
                        "lineage_id": name,
                        "expected_sample_version": 1,
                    },
                ),
                ["lin-a", "lin-b"],
            )
        )
        assert sorted(r.status_code for r in edits) == [200, 409]
        assert sole(http) == next(r.json() for r in edits if r.status_code == 200)
        assert sole(http)["sample_version"] == 2


def test_status_only_does_not_invalidate_digest_but_blocks_stale_transition(eval_client):
    http = eval_client
    current = http.post(CREATE, json=payload(status="active")).json()
    change = {"expected_sample_version": 1, "expected_status": "active", "status": "suspect_defect"}
    result = http.patch(HEAD, json=change)
    assert result.status_code == 200
    assert result.json() == current | {"status": "suspect_defect"}
    assert http.patch(HEAD, json=change | {"status": "excluded"}).status_code == 409
    assert sole(http) == result.json()


def test_append_tags_merges_current_head_and_mixed_stale_write_is_atomic(eval_client):
    http = eval_client
    http.post(CREATE, json=payload(custom_tags=["deleted"]))
    current = http.patch(HEAD, json={"custom_tags": ["peer"]}).json()
    assert current["sample_version"] == 2
    changes = {"append_tags": ["mine", "peer", "mine"]}
    stale = changes | {"expected_sample_version": 1, "difficulty": "hard"}
    assert http.patch(HEAD, json=stale).status_code == 409
    assert sole(http) == current
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(
            lambda patch: http.patch(HEAD, json=patch), [changes, {"append_tags": ["third"]}]
        )
        assert a.status_code == b.status_code == 200
    result = sole(http)
    assert result["custom_tags"] in (["peer", "mine", "third"], ["peer", "third", "mine"])
    assert result["sample_version"] == 4
    assert http.patch(HEAD, json=changes).json() == result
    assert http.patch(HEAD, json=changes | {"custom_tags": []}).status_code == 422
    assert (
        http.patch(HEAD, json={"expected_sample_version": True, "language": "cpp"}).status_code
        == 422
    )
    assert sole(http) == result

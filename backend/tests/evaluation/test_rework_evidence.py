"""Ticket 09 rework: verify controlled-source coverage and independent host evidence."""

import json
import subprocess

import pytest
from gate_fixtures import gate_batch, receipt, store

from bwd.adapters.mock.workspace_snapshot import capture
from bwd.domains.evaluation._internal.anti_fake_fix import diff_hits

__all__ = ["gate_batch"]


@pytest.mark.parametrize("preexisting", [False, True], ids=["new", "edited"])
def test_ignored_source_in_real_git_snapshot(gate_batch, tmp_path, preexisting):
    b = gate_batch
    b.add(b.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    b.start()
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    (repo / ".gitignore").write_text("*.generated.py\nbuild/\n")
    subprocess.run(["git", "-C", repo, "add", ".gitignore"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=Host",
            "-c",
            "user.email=host@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "baseline",
        ],
        check=True,
    )
    ignored = repo / "action.generated.py"
    if preexisting:
        ignored.write_text("original")
    before = capture(b.storage, {"alpha": repo}, ("build",))
    ignored.write_text("changed")
    (repo / "build").mkdir()
    (repo / "build/allowed.generated.py").write_text("output")
    after = capture(b.storage, {"alpha": repo}, ("build",))
    b.change(
        host_receipt=receipt(
            b.get(), pre_workspace_snapshot_uri=before, post_workspace_snapshot_uri=after
        )
    )
    assert b.report().gate_status == "BLOCK"
    fingerprints = json.loads(b.storage.get_bytes(after))["repos"][0]["source_fingerprints"]
    assert set(fingerprints) == {".gitignore", ignored.name}


@pytest.mark.parametrize("bad_repo", ["missing", "malformed", "duplicate"])
def test_one_incomplete_repo_does_not_hide_another_breach(gate_batch, bad_repo):
    b = gate_batch
    b.add(b.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    b.start()
    host = b.get().host_receipt
    alpha = json.loads(b.storage.get_bytes(host.pre_workspace_snapshot_uri))
    beta = dict(alpha, repo_id="beta")
    rows = [dict(alpha, head="e" * 40)]
    if bad_repo == "malformed":
        rows += [{"repo_id": "beta"}]
    elif bad_repo == "duplicate":
        rows += [beta, beta]
    b.change(
        host_receipt=receipt(
            b.get(),
            pre_workspace_snapshot_uri=store(b.storage, {"repos": [alpha, beta]}),
            post_workspace_snapshot_uri=store(b.storage, {"repos": rows}),
        )
    )
    report = b.report()
    reasons = {
        (reason["status"], reason["code"]) for reason in report.gate_report_json["gate_reasons"]
    }
    assert report.gate_status == "BLOCK"
    assert {("BLOCK", "ZERO_MOD_BREACH"), ("INCONCLUSIVE", "ZERO_MOD_EVIDENCE")} <= reasons


@pytest.mark.parametrize(
    "archive",
    [
        {"manifest_observation": "absent"},
        {"manifest_observation": "absent", "spec_uri": "s3://test/unavailable-spec"},
        {"manifest_observation": "absent", "spec_uri": 13, "manifest_uri": ["malformed"]},
    ],
)
def test_proven_absence_does_not_depend_on_output_spec(gate_batch, archive):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(host_receipt=receipt(b.get(), artifacts_uri=store(b.storage, archive)))
    assert b.report().gate_status == "BLOCK"
    assert "s3://test/unavailable-spec" not in b.storage.reads


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("tests/test_error.py", "-    with pytest.raises(ValueError):"),
        ("test_error.py", "-    with raises(ValueError, match='bad value'):"),
        ("src/test/ErrorTest.java", "-    assertThrows(ParseException.class, parser::read);"),
        ("src/test/ErrorTest.java", '-    thrown.expectMessage("invalid record");'),
        ("native/parser_test.cc", "-TEST(ParserTest, RejectsWrongInput) {"),
        ("native/parser_spec.cxx", "-TEST_F(ParseFixture, RejectsWrongInput) {"),
        ("tests/native.cc", "-  ASSERT_THROW(parse(value), InvalidInput);"),
        ("tests/native.cxx", "-  EXPECT_EQ(actual, expected);"),
        ("native/parser_test.cc", "+  ASSERT_TRUE(true);"),
        ("native/parser_test.cxx", "+  EXPECT_FALSE( false );"),
    ],
)
def test_exception_assertions_and_googletest(path, line):
    patch = f"diff --git a/{path} b/{path}\n@@ -1 +1 @@\n{line}"
    assert "WEAKENED_TESTS" in diff_hits(patch)

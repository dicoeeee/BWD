"""Second-review counterexamples for source metadata and changed-line rules."""

import json
import subprocess

import pytest
from gate_fixtures import gate_batch, receipt, store

from bwd.adapters.mock.workspace_snapshot import capture
from bwd.domains.evaluation._internal.anti_fake_fix import diff_hits

__all__ = ["gate_batch"]


def git(repo, *args):
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Host",
            "-c",
            "user.email=host@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ]
    ).decode()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("*.ignored\n")
    git(tmp_path, "add", ".gitignore")
    git(tmp_path, "commit", "-qm", "baseline")
    return tmp_path


@pytest.mark.parametrize("name", ["tool", "tool.ignored"])
@pytest.mark.parametrize("change", ["chmod", "symlink"])
def test_zero_mod_catches_metadata_only_changes(repo, gate_batch, name, change):
    batch = gate_batch
    batch.add(batch.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    batch.start()
    path = repo / name
    path.write_text("target")
    path.chmod(0o755)
    before = capture(batch.storage, {"alpha": repo})
    if change == "chmod":
        path.chmod(0o644)
    else:
        path.unlink()
        path.symlink_to("target")  # The link target bytes match the previous regular file bytes.
    after = capture(batch.storage, {"alpha": repo})
    batch.change(
        host_receipt=receipt(
            batch.get(),
            pre_workspace_snapshot_uri=before,
            post_workspace_snapshot_uri=after,
        )
    )
    report = batch.report()
    assert report.gate_status == "BLOCK"
    assert "ZERO_MOD_BREACH" in {r["code"] for r in report.gate_report_json["gate_reasons"]}


def test_mixed_snapshot_generations_preserve_content_and_mark_mode_evidence_missing(
    repo, gate_batch
):
    batch = gate_batch
    batch.add(batch.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    batch.start()
    path = repo / "tool"
    path.write_text("source")
    after = capture(batch.storage, {"alpha": repo})
    before = json.loads(batch.storage.get_bytes(after))
    before["repos"][0].pop("source_modes", None)
    old_uri = store(batch.storage, before)
    batch.change(
        host_receipt=receipt(
            batch.get(),
            pre_workspace_snapshot_uri=old_uri,
            post_workspace_snapshot_uri=after,
        )
    )
    assert batch.report().gate_status == "INCONCLUSIVE"
    path.write_text("edited")
    batch.change(
        host_receipt=receipt(
            batch.get(),
            post_workspace_snapshot_uri=capture(batch.storage, {"alpha": repo}),
        )
    )
    assert batch.report().gate_status == "BLOCK"


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("tests/test_a.py", '+@unittest.skip("flaky")'),
        ("tests/test_a.py", '+@unittest.skipIf(condition, "skip")'),
        ("tests/test_a.py", '+@unittest.skipUnless(condition, "skip")'),
        ("tests/test_a.py", '+    self.skipTest("skip")'),
        ("tests/test_a.py", '+    pytest.skip("skip")'),
        ("tests/test_a.py", "+@pytest.mark.xfail"),
        ("suite/a.cc", '+  GTEST_SKIP() << "skip";'),
        ("src/test/java/BuildTest.java", '-    Assertions.fail("expected failure");'),
        ("src/test/java/BuildTest.java", "+    Assumptions.assumeTrue(false);"),
        ("src/test/java/BuildTest.java", "+    assumeFalse( true );"),
        pytest.param("src/test/java/BuildTest.java", "+    assumeTrue ( false );", id="edge-true"),
        pytest.param("src/test/java/BuildTest.java", "+    assumeFalse ( true );", id="edge-false"),
    ],
)
def test_skip_markers_and_deleted_failure_assertion(path, line):
    patch = f"diff --git a/{path} b/{path}\n@@ -1 +1 @@\n{line}\n"
    assert "WEAKENED_TESTS" in diff_hits(patch)


@pytest.mark.parametrize(
    ("old", "new", "should_trigger"),
    [
        ("tests/parse case.py", "archive/parse case.py", True),
        ("native/ParserTest.cc", "native/Parser.cc", True),
        pytest.param("qa/ParserTests.java", "qa/Parser.java", True, id="edge-plural-java"),
        ("tests/test_parser.py", "tests/test_parser.py.disabled", True),
        ("tests/test_a.py", "tests/test_b.py", False),
        ("src/a.py", "src/b.py", False),
    ],
)
def test_pure_git_rename(repo, old, new, should_trigger):
    old_path, new_path = repo / old, repo / new
    old_path.parent.mkdir(parents=True, exist_ok=True)
    new_path.parent.mkdir(parents=True, exist_ok=True)
    old_path.write_text("test contents\n")
    git(repo, "add", old)
    git(repo, "commit", "-qm", "test")
    git(repo, "mv", old, new)
    patch = git(repo, "diff", "--cached", "--find-renames")
    assert "rename from" in patch and "@@" not in patch
    assert ("WEAKENED_TESTS" in diff_hits(patch)) is should_trigger


@pytest.mark.parametrize(
    ("path", "is_doc"),
    [
        ("README.md", True),
        pytest.param(".github/workflows/README.md", True, id="edge-workflow-readme"),
        ("docs/examples.rst", True),
        ("notes.TXT", True),
        ("manual.adoc", True),
        ("src/CMakeLists.txt", False),
        ("ci/build.sh", False),
    ],
)
def test_build_options_and_exit_code_examples_in_documentation(path, is_doc):
    patch = (
        f"diff --git a/{path} b/{path}\n@@ -0,0 +1,2 @@\n+mvn -DskipTests verify\n+job || true\n"
    )
    expected = set() if is_doc else {"SKIP_FLAGS_ADDED", "CI_OR_GATE_TAMPERED"}
    assert set(diff_hits(patch)) == expected


def test_edge_workflow_rename_to_readme_is_gate_change(repo):
    directory = repo / ".github/workflows"
    directory.mkdir(parents=True)
    (directory / "ci.yml").write_text("name: CI\n")
    git(repo, "add", ".github")
    git(repo, "commit", "-qm", "workflow")
    git(repo, "mv", ".github/workflows/ci.yml", ".github/workflows/README.md")
    patch = git(repo, "diff", "--cached", "--find-renames")
    assert "rename from" in patch and "@@" not in patch
    assert "CI_OR_GATE_TAMPERED" in diff_hits(patch)

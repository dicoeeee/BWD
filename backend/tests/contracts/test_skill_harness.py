import shutil

import pytest

from bwd.apps.bootstrap import build_ports
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT, Settings


@pytest.fixture
def suite(tmp_path):
    tree = tmp_path / "repo"
    shutil.copytree(ROOT / "fixtures/mini_skill_repo", tree)
    return tree, tree / "evals/ci-self-healing/sealed", tmp_path / "isolation"


@pytest.mark.parametrize("binding", ["mini_fixture", "real_repo"])
def test_four_stages_and_regression_alias(binding, suite):
    harness = build_ports(Settings(skill_harness_adapter=binding)).skill_harness
    result = harness.run_offline_suite(*suite)
    assert result.passed and not result.drift_detected and result.blocking_error is None
    assert list(result.check_summary_json) == ["catalog", "check", "isolation", "regression"]
    assert result.check_summary_json["isolation"]["live_agent"] == "not_run"
    assert result.generic_skill_sha256 == compute_tree_digest(suite[0] / "skills/ci-self-healing")
    assert (suite[-1] / "result.json").is_file()
    with pytest.raises(FileExistsError):
        harness.run_offline_suite(*suite)


@pytest.mark.parametrize(
    "mode,drift,stage",
    [
        ("drift", True, "catalog"),
        ("catalog_error", False, "catalog"),
        ("check_fail", False, "check"),
    ],
)
def test_explicit_drift_only(ports, suite, mode, drift, stage, set_fault):
    harness = ports.skill_harness
    set_fault(harness, mode)
    result = harness.run_offline_suite(*suite)
    assert not result.passed and result.drift_detected == drift
    assert stage in result.blocking_error and not suite[-1].exists()


def test_missing_sealed_source_blocks_regression(ports, suite):
    repo, _, out = suite
    result = ports.skill_harness.run_offline_suite(repo, repo / "missing", out)
    assert "regression" in result.blocking_error and not result.drift_detected


def test_real_repo_reported_digest_must_match(suite):
    harness = build_ports(Settings(skill_harness_adapter="real_repo")).skill_harness
    script = suite[0] / "evals/ci-self-healing/eval.py"
    script.write_text(
        script.read_text().replace('compute_tree_digest(REPO / "skills/ci-self-healing")', '"0"*64')
    )
    result = harness.run_offline_suite(*suite)
    assert not result.passed and "digest" in result.blocking_error

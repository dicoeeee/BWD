import json
import subprocess
import sys

from s8_fixtures import CAT, PROFILE, SKILL, s8_repos

from bwd.kernel.settings import ROOT

__all__ = ["s8_repos"]


def test_fixture_entrypoint_drift_duplicate_and_configs(tmp_path):
    import shutil

    tree = shutil.copytree(ROOT / "fixtures/mini_skill_repo", tmp_path / "mini")
    cmd = [sys.executable, "evals/ci-self-healing/eval.py", "catalog"]
    (tree / SKILL).write_text((tree / SKILL).read_text() + "。")
    drift = subprocess.run(cmd, cwd=tree, capture_output=True, text=True)
    assert drift.returncode == 2 and "requirement sources changed" in drift.stderr
    (tree / CAT).write_text(json.dumps(json.loads((tree / CAT).read_text()) * 2))
    bad = subprocess.run(cmd, cwd=tree, capture_output=True, text=True)
    assert bad.returncode == 2 and "duplicate case ID" in bad.stderr
    assert "requirement sources changed" not in bad.stderr
    configs = ROOT / "fixtures/enterprise_configs"
    assert all(
        (configs / p).is_file() for p in (PROFILE, "enterprise-policy.json", "case-source.md")
    )
    assert not (tree / PROFILE).exists()


def test_exact_utf8_cap_and_skip_identity():
    from bwd.domains.workbench._internal.s8_checks import allowed_skips, within_growth

    assert within_growth(b"a" * 100, ("a" * 100 + "中").encode())
    assert not within_growth(b"a" * 99, ("a" * 99 + "中").encode())
    assert within_growth(b"abcd", b"abc")
    assert allowed_skips({"skipped": 1, "skipped_ids": ["slow"]}, ["slow"])
    assert not allowed_skips({"skipped": 1}, ["slow"])
    assert not allowed_skips({"skipped": 1, "skipped_ids": ["unknown"]}, ["slow"])

"""Shared HTTP, Git repository, and JSON evidence helpers for 11b E2E acceptance tests."""

import shutil
from pathlib import Path

from eval_fixtures import sample
from s8_fixtures import EVAL, WB, bind, checked, manual, review, verify
from skill_fixtures import MR, SKILLS, bind_scope, exchange, register
from sqlalchemy import text

from bwd.adapters.git import git
from bwd.kernel.settings import ROOT

__all__ = [
    "EVAL",
    "MR",
    "SKILLS",
    "WB",
    "add_sample",
    "bind_scope",
    "checked",
    "coords",
    "exchange",
    "make_skill_repo",
    "manual",
    "register",
    "review",
    "standard_body",
    "trial_count",
    "verify",
]

ENTRY_BASE = """#!/bin/sh
# Local validation
test "$1" = local_compile
printf "%s\\n" entry
true
true
true
true
true
true
# Additional checks
exit 0
"""


def make_skill_repo(
    repos,
    repo_name: str,
    *,
    skill_dir: str,
    eval_dir: str,
    sealed_path: str,
    entry_script: str | None = None,
    run_local_in_isolation: bool = False,
) -> tuple[Path, str]:
    """Create an independent bare + working Skill Git repo under s8_repos.root."""
    tree = repos.root / repo_name
    fixtures = ROOT / "fixtures/mini_skill_repo"
    (tree / skill_dir).parent.mkdir(parents=True, exist_ok=True)
    (tree / eval_dir).parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(fixtures / "skills/ci-self-healing", tree / skill_dir)
    shutil.copytree(fixtures / "evals/ci-self-healing", tree / eval_dir)
    sealed = tree / sealed_path
    sealed.parent.mkdir(parents=True, exist_ok=True)
    (tree / eval_dir / "sealed").rename(sealed)
    if entry_script is not None:
        script_path = tree / entry_script
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(ENTRY_BASE)
    behaviors = tree / eval_dir / "behaviors.json"
    behaviors.write_text(behaviors.read_text().replace("skills/ci-self-healing", skill_dir))
    harness = tree / eval_dir / "eval.py"
    code = harness.read_text().replace("skills/ci-self-healing", skill_dir)
    if run_local_in_isolation and entry_script is not None:
        code = code.replace(
            "    args = parser.parse_args()",
            "    args = parser.parse_args()\n"
            '    if args.suite == "isolation":\n'
            "        import subprocess\n"
            f'        subprocess.run(["/bin/sh", "{entry_script}", "local_compile"], '
            'env={"PATH": "/usr/bin:/bin"}, check=True, capture_output=True)',
        )
    harness.write_text(code)
    git(tree, "init", "-q", "--template=", "-b", "main")
    git(tree, "add", ".")
    git(tree, "commit", "-qm", f"seed {repo_name}")
    bare = repos.root / f"{repo_name}.git"
    git(tree, "clone", "--bare", ".", str(bare))
    git(bare, "update-ref", "refs/bwd/seed", "main")
    return tree, git(tree, "rev-parse", "HEAD").strip()


def coords(receipt: dict) -> dict:
    return {
        k: receipt[k]
        for k in ("candidate_repo", "candidate_tag", "candidate_commit", "package_root")
        if k in receipt
    }


def add_sample(
    client,
    key: str,
    *,
    product: str = "alpha",
    entry: str = MR,
    tier: str = "product",
    grade: str = "p1_core",
    **fields,
) -> dict:
    body = sample(
        key,
        product_id=product,
        entry_scenario=entry,
        status="active",
        is_must_pass=grade == "p0_must_pass",
    ).model_dump(mode="json")
    return checked(
        client.post(
            EVAL + "/samples", json=body | dict(sample_tier=tier, sample_grade=grade, **fields)
        )
    )


def standard_body(dataset: dict, receipt: dict, batch_id: str, **extra) -> dict:
    skill_ref = {
        "generic_skill_sha256": receipt["generic_skill_sha256"],
        "enterprise_bundle_sha256": receipt["enterprise_bundle_sha256"],
        "skill_download_config": coords(receipt),
    }
    return bind(
        dict(
            batch_run_id=batch_id,
            dataset_version=dataset["dataset_version"],
            dataset_manifest_sha256=dataset["manifest_sha256"],
            optimization_goal="efficiency",
            gate_rule_version="v1",
            rules=[{"filters": {"language": "java"}}],
            baseline_skill_ref=skill_ref,
            **extra,
        ),
        receipt,
    )


def trial_count(engine, batch_id: str) -> int:
    with engine.connect() as db:
        return int(
            db.scalar(
                text("SELECT count(*) FROM legacy_eval.eval_runs WHERE batch_run_id=:id"),
                {"id": batch_id},
            )
            or 0
        )

import pytest
from eval_fixtures import active, batch
from s8_fixtures import GENERIC, s8_repos

from bwd.adapters.git import git
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError

__all__ = ["s8_repos"]


def test_host_requires_verified_coordinates_even_with_warm_cache(s8_repos, eval_api, key):
    tree = s8_repos.root / GENERIC
    bare = s8_repos.root / (GENERIC + ".git")
    (tree / "linked").symlink_to(tree / "skills", target_is_directory=True)
    git(tree, "add", "linked")
    git(tree, "commit", "-qm", "Symlink fixture")
    tag = "candidate-host-check"
    git(tree, "push", str(bare), "HEAD:refs/tags/" + tag)
    coords = dict(
        candidate_repo=GENERIC,
        candidate_commit=git(tree, "rev-parse", "HEAD").strip(),
        candidate_tag=tag,
        package_root="skills/ci-self-healing",
    )
    active(eval_api, key)

    def trigger(config, attempt):
        return eval_api.trigger_run(
            batch(
                key,
                batch_run_id=f"batch-{attempt}",
                idempotency_key=f"key-{attempt}",
                skill_download_config=config,
            )
        )

    for root in (coords["package_root"], "evals/ci-self-healing"):
        run = trigger(coords | {"package_root": root}, root)
        status = eval_api.get_run_status(run.run_uuid)
        assert status.actual_enterprise_bundle_sha256 == compute_tree_digest(
            tree / root, packaged=True
        )
    for i, invalid in enumerate(
        (
            {"candidate_tag": tag},
            {"candidate_repo": GENERIC},
            coords | {"candidate_repo": "outside"},
            coords | {"package_root": "../outside"},
            coords | {"package_root": "linked/ci-self-healing"},
            coords | {"candidate_commit": "0" * 40},
            coords | {"bundle_archive_path": "alternate"},
        )
    ):
        with pytest.raises(ConflictError):
            trigger(invalid, i)
    git(bare, "update-ref", "refs/tags/" + tag, "main")
    with pytest.raises(ConflictError):
        trigger(coords, "moved")

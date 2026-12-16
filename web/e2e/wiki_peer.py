"""Run the real API with one competing Git write in the disposable Wiki repository."""

import runpy
import sys
from unittest.mock import patch

from bwd.adapters.mock.kb_git import LocalBareGit
from bwd.kernel.settings import ROOT, Settings


def main(migration_id):
    config = Settings()
    root = config.demo_git_dir.resolve()
    if not (root.parent.parent == ROOT / ".local_runtime" and root.parent.name.startswith("web-")
            and config.storage_bucket.startswith("bwd-web-") and "/bwd_web_" in config.postgres_dsn):
        raise ValueError("Expected isolated web services")
    commit = LocalBareGit.commit_candidate_edit
    pending = True

    def interleave(git, repo, branch, path, content, blob, message, **kwargs):
        nonlocal pending
        if pending and git.directory == root and message == f"Apply Wiki review {migration_id}":
            pending = False
            assert repo == "bwd-kb-alpha" and branch == "candidate/wiki"
            peer = commit(git, repo, branch, "peer.txt", "peer change", None, "Concurrent edit")
            print("Wiki peer advanced candidate/wiki", peer.commit_sha, "before", migration_id)
        return commit(git, repo, branch, path, content, blob, message, **kwargs)

    with patch.object(LocalBareGit, "commit_candidate_edit", interleave):
        runpy.run_module("bwd.apps.api.main", run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1])

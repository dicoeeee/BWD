"""Recorded MR exchanges, with real local Git ranges for multi-repo scenarios."""

import json
from pathlib import Path

from bwd.adapters.git import commit_sha, git
from bwd.adapters.mock.collector_history import load_history
from bwd.kernel.dtos import RepoCommitRange, RepoFileRef
from bwd.kernel.errors import NotFoundError
from bwd.ports.code_host import ComputedGitDiff, MrLifecycleSnapshot


class CodeHostMrMock:
    def __init__(self, samples: Path) -> None:
        self._mrs: dict[tuple[str, str], MrLifecycleSnapshot] = {}
        self._diffs: dict[tuple[str, str, str], ComputedGitDiff | Path] = {}
        history = load_history(samples)
        self._mrs.update(history.lifecycles)
        self._diffs.update(history.diffs)
        for path in sorted(samples.glob("*/mr.json")):
            raw = json.loads(path.read_bytes())
            ranges = []
            for row in raw["repo_diff_ranges"]:
                r = RepoCommitRange.model_validate(
                    {k: row[k] for k in RepoCommitRange.model_fields}
                )
                ranges.append(r)
                head = r.green_sha or r.source_head_sha
                if (
                    head is None
                    or row["diff_head_sha"] != head
                    or row["diff_base_sha"] != r.failed_sha
                ):
                    raise ValueError("Invalid recorded source-branch range")
                self._diffs[r.repo_id, r.failed_sha, head] = ComputedGitDiff(
                    diff_text=(path.parent / row["diff_uri"]).read_text(),
                    modified_files=tuple(
                        RepoFileRef(**f)
                        for f in raw["human_modified_files"]
                        if f["repo_id"] == r.repo_id
                    ),
                )
            life = MrLifecycleSnapshot.model_validate(
                {
                    **{k: raw[k] for k in MrLifecycleSnapshot.model_fields if k in raw},
                    "repo_ranges": ranges,
                }
            )
            self._mrs[life.repo_id, life.mr_iid] = life
            if life.repo_id == "beta-web":
                self._beta_variants(life)

    def _beta_variants(self, life: MrLifecycleSnapshot) -> None:
        self._mrs[life.repo_id, "43"] = life.model_copy(update={"mr_iid": "43"})
        r = life.repo_ranges[0].model_copy(
            update={
                "green_sha": None,
                "source_head_sha": "b" * 40,
                "merged_sha": "c" * 40,
            }
        )
        self._mrs[life.repo_id, "44"] = life.model_copy(
            update={"mr_iid": "44", "repo_ranges": (r,)}
        )
        self._diffs[r.repo_id, r.failed_sha, "b" * 40] = ComputedGitDiff(
            diff_text="diff --git a/Dockerfile b/Dockerfile\n--- a/Dockerfile\n+++ b/Dockerfile\n"
            "@@ -1 +1 @@\n-FROM pnpm:8\n+FROM pnpm:9\n",
            modified_files=(RepoFileRef(repo_id=r.repo_id, path="Dockerfile"),),
        )

    def register(self, snapshot: MrLifecycleSnapshot, repos: dict[str, Path]) -> None:
        ranges = {}
        for r in snapshot.repo_ranges:
            head = r.green_sha or r.source_head_sha
            if head:
                key = (r.repo_id, r.failed_sha, head)
                if r.repo_id in repos:
                    ranges[key] = repos[r.repo_id]
                elif key not in self._diffs:
                    raise NotFoundError("No repository for this MR range")
        self._diffs.update(ranges)
        self._mrs[snapshot.repo_id, snapshot.mr_iid] = snapshot

    def get_mr_lifecycle(self, repo_id: str, mr_iid: str) -> MrLifecycleSnapshot:
        try:
            return self._mrs[repo_id, mr_iid]
        except KeyError:
            raise NotFoundError("Unknown MR") from None

    def compute_commit_diff(self, repo_id: str, base_sha: str, head_sha: str) -> ComputedGitDiff:
        source = self._diffs.get((repo_id, base_sha, head_sha))
        if source is None:
            raise NotFoundError("Unknown MR source-branch range")
        if isinstance(source, ComputedGitDiff):
            return source
        refs = (commit_sha(source, base_sha), commit_sha(source, head_sha), "--")
        opts = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames")
        paths = git(source, *opts, "--name-only", "-z", *refs).split("\0")
        return ComputedGitDiff(
            diff_text=git(source, *opts, "--binary", *refs),
            modified_files=tuple(RepoFileRef(repo_id=repo_id, path=p) for p in paths if p),
        )

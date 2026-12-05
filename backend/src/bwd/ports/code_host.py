from datetime import datetime
from typing import Protocol

from bwd.kernel.dtos import RepoCommitRange, RepoFileRef
from bwd.kernel.enums import MrLifecycleState
from bwd.ports.common import Record


class MrLifecycleSnapshot(Record):
    repo_id: str
    mr_iid: str
    mr_state: MrLifecycleState
    merged_at: datetime | None = None
    reverted_event: bool = False
    reverted_at: datetime | None = None
    repo_ranges: tuple[RepoCommitRange, ...]


class ComputedGitDiff(Record):
    diff_text: str
    modified_files: tuple[RepoFileRef, ...]


class CodeHostMrPort(Protocol):
    def get_mr_lifecycle(self, repo_id: str, mr_iid: str) -> MrLifecycleSnapshot: ...
    def compute_commit_diff(
        self, repo_id: str, base_sha: str, head_sha: str
    ) -> ComputedGitDiff: ...

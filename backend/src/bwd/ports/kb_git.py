from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from bwd.ports.common import Record


class GitCommitReceipt(Record):
    repo_id: str
    branch: str
    file_path: str
    commit_sha: str
    blob_sha: str


class GitFileChange(Record):
    commit_sha: str
    message: str


class GitTagReceipt(Record):
    repo_id: str
    tag_name: str
    commit_sha: str


class PromotionPrReceipt(Record):
    pr_id: str
    source_repo_id: str
    target_repo_id: str
    branch: str
    source_commit_sha: str
    title: str
    body: str
    url: str


@dataclass(frozen=True)
class GitBlob:
    blob_sha: str
    content: bytes


class KbGitPort(Protocol):
    def open_worktree(self, repo_id: str, ref: str) -> AbstractContextManager[Path]: ...
    def verified_enterprise_commit(
        self,
        skill_repo: str,
        skill_commit: str,
        enterprise_repo: str,
        enterprise_ref: str,
        *,
        skill_id: str | None = None,
        skill_dir: str | None = None,
    ) -> str: ...
    def apply_diff(self, tree: Path, diff: str, allowed: Sequence[str]) -> str: ...
    def commit_files(self, tree: Path, paths: Sequence[str], message: str) -> str: ...
    def resolve_commit(self, repo_id: str, ref: str) -> str: ...
    def read_tree(self, repo_id: str, commit_sha: str) -> dict[str, GitBlob]: ...
    def last_file_change(
        self, repo_id: str, commit_sha: str, file_path: str
    ) -> GitFileChange | None: ...
    def clone_or_fetch(self, repo_id: str) -> Path: ...
    def checkout_clean_worktree(self, repo_id: str, ref: str) -> Path: ...
    def list_tracked_files_sha(self, worktree: Path) -> dict[str, str]: ...
    def commit_candidate_edit(
        self,
        repo_id: str,
        branch: str,
        file_path: str,
        content: str,
        expected_blob_sha: str | None,
        message: str,
        *,
        expected_base_commit: str | None = None,
        base_repo_id: str | None = None,
    ) -> GitCommitReceipt: ...
    def create_immutable_tag(
        self,
        repo_id: str,
        ref: str,
        tag_name: str,
        message: str,
    ) -> GitTagReceipt: ...
    def create_promotion_pr(
        self,
        source_repo_id: str,
        target_repo_id: str,
        branch: str,
        title: str,
        body: str,
        *,
        expected_head_sha: str | None = None,
    ) -> PromotionPrReceipt: ...
    def diff_between_commits(
        self,
        repo_id: str,
        file_path: str,
        from_sha: str,
        to_sha: str,
    ) -> str: ...

from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from bwd.ports.kb_git import (
    GitBlob,
    GitCommitReceipt,
    GitFileChange,
    GitTagReceipt,
    PromotionPrReceipt,
)


class EnterpriseGit:
    def open_worktree(self, repo_id: str, ref: str) -> AbstractContextManager[Path]:
        raise NotImplementedError("EnterpriseGit is not configured")

    def verified_enterprise_commit(
        self,
        skill_repo: str,
        skill_commit: str,
        enterprise_repo: str,
        enterprise_ref: str,
        *,
        skill_id: str | None = None,
        skill_dir: str | None = None,
    ) -> str:
        raise NotImplementedError("EnterpriseGit is not configured")

    def apply_diff(self, tree: Path, diff: str, allowed: Sequence[str]) -> str:
        raise NotImplementedError("EnterpriseGit is not configured")

    def commit_files(self, tree: Path, paths: Sequence[str], message: str) -> str:
        raise NotImplementedError("EnterpriseGit is not configured")

    def resolve_commit(self, repo_id: str, ref: str) -> str:
        raise NotImplementedError("EnterpriseGit is not configured")

    def read_tree(self, repo_id: str, commit_sha: str) -> dict[str, GitBlob]:
        raise NotImplementedError("EnterpriseGit is not configured")

    def clone_or_fetch(self, repo_id: str) -> Path:
        raise NotImplementedError("EnterpriseGit is not configured")

    def last_file_change(
        self, repo_id: str, commit_sha: str, file_path: str
    ) -> GitFileChange | None:
        raise NotImplementedError("EnterpriseGit is not configured")

    def checkout_clean_worktree(self, repo_id: str, ref: str) -> Path:
        raise NotImplementedError("EnterpriseGit is not configured")

    def list_tracked_files_sha(self, worktree: Path) -> dict[str, str]:
        raise NotImplementedError("EnterpriseGit is not configured")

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
    ) -> GitCommitReceipt:
        raise NotImplementedError("EnterpriseGit is not configured")

    def create_immutable_tag(
        self,
        repo_id: str,
        ref: str,
        tag_name: str,
        message: str,
    ) -> GitTagReceipt:
        raise NotImplementedError("EnterpriseGit is not configured")

    def create_promotion_pr(
        self,
        source_repo_id: str,
        target_repo_id: str,
        branch: str,
        title: str,
        body: str,
        *,
        expected_head_sha: str | None = None,
    ) -> PromotionPrReceipt:
        raise NotImplementedError("EnterpriseGit is not configured")

    def diff_between_commits(
        self,
        repo_id: str,
        file_path: str,
        from_sha: str,
        to_sha: str,
    ) -> str:
        raise NotImplementedError("EnterpriseGit is not configured")

"""Local bare repositories; each candidate edit uses a private index and ref CAS."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from bwd.adapters.git import commit_sha, git
from bwd.kernel.digests import validate_repo_id
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.errors import GitConflictError, NotFoundError
from bwd.ports.kb_git import GitCommitReceipt, GitTagReceipt, PromotionPrReceipt


def _check_path(repo_id: str, path: str) -> None:
    RepoFileRef(repo_id=repo_id, path=path)
    if ".git" in path.lower().split("/"):
        raise ValueError("Git metadata cannot be edited")


def _branch(repo: Path, branch: str) -> str:
    ref = f"refs/heads/{branch}"
    git(repo, "check-ref-format", ref)
    return ref


class LocalBareGit:
    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()

    def clone_or_fetch(self, repo_id: str) -> Path:
        # The hosted bare repo IS the local mirror. No cached ref can go stale.
        repo = self.directory / f"{validate_repo_id(repo_id)}.git"
        if repo.is_symlink() or not (repo / "HEAD").is_file():
            raise NotFoundError("Unknown bare repository")
        if git(repo, "rev-parse", "--is-bare-repository").strip() != "true":
            raise ValueError("Expected a bare repository")
        return repo

    def checkout_clean_worktree(self, repo_id: str, ref: str) -> Path:
        repo = self.clone_or_fetch(repo_id)
        sha = commit_sha(repo, ref)
        tree = self.directory / ".worktrees" / uuid4().hex
        git(repo, "worktree", "add", "--detach", str(tree), sha)
        return tree

    def list_tracked_files_sha(self, worktree: Path) -> dict[str, str]:
        files = {}
        for entry in git(worktree, "ls-files", "--stage", "-z").split("\0"):
            if entry:
                fields, path = entry.split("\t", 1)
                mode, blob, stage = fields.split()
                if ".DS_Store" in Path(path).parts:
                    continue
                if stage != "0" or mode not in ("100644", "100755"):
                    raise ValueError("Expected regular tracked files in the index")
                files[path] = blob
        return files

    def commit_candidate_edit(
        self,
        repo_id: str,
        branch: str,
        file_path: str,
        content: str,
        expected_blob_sha: str | None,
        message: str,
    ) -> GitCommitReceipt:
        _check_path(repo_id, file_path)
        repo = self.clone_or_fetch(repo_id)
        ref = _branch(repo, branch)
        try:
            previous = commit_sha(repo, ref)
        except subprocess.CalledProcessError:
            previous = ""
        base = previous or commit_sha(repo, "refs/heads/main")
        existing = git(repo, "ls-tree", "-z", base, "--", file_path)
        mode, current = "100644", None
        if existing:
            mode, _, current = existing.split("\t", 1)[0].split()
        if current != expected_blob_sha or mode not in ("100644", "100755"):
            raise GitConflictError("Target blob changed")
        blob = git(repo, "hash-object", "-w", "--stdin", data=content).strip()
        with TemporaryDirectory() as tmp:
            index = Path(tmp) / "index"
            git(repo, "read-tree", base, index=index)
            git(repo, "update-index", "--add", "--cacheinfo", mode, blob, file_path, index=index)
            tree = git(repo, "write-tree", index=index).strip()
        sha = git(repo, "commit-tree", tree, "-p", base, "-m", message).strip()
        try:
            git(repo, "update-ref", "--no-deref", ref, sha, previous)
        except subprocess.CalledProcessError as error:
            raise GitConflictError("Branch changed during edit") from error
        return GitCommitReceipt(
            repo_id=repo_id, branch=branch, file_path=file_path, commit_sha=sha, blob_sha=blob
        )

    def create_immutable_tag(
        self,
        repo_id: str,
        ref: str,
        tag_name: str,
        message: str,
    ) -> GitTagReceipt:
        repo = self.clone_or_fetch(repo_id)
        sha = commit_sha(repo, ref)
        git(repo, "check-ref-format", f"refs/tags/{tag_name}")
        try:
            git(repo, "tag", "-a", "-m", message, "--", tag_name, sha)
        except subprocess.CalledProcessError as error:
            raise GitConflictError("Cannot create immutable tag") from error
        return GitTagReceipt(repo_id=repo_id, tag_name=tag_name, commit_sha=sha)

    def create_promotion_pr(
        self,
        source_repo_id: str,
        target_repo_id: str,
        branch: str,
        title: str,
        body: str,
    ) -> PromotionPrReceipt:
        source = self.clone_or_fetch(source_repo_id)
        target = self.clone_or_fetch(target_repo_id)
        head = commit_sha(source, _branch(source, branch))
        pr_id = uuid4().hex
        path = target / "bwd-pr" / f"{pr_id}.json"
        path.parent.mkdir(exist_ok=True)
        receipt = PromotionPrReceipt(
            pr_id=pr_id,
            source_repo_id=source_repo_id,
            target_repo_id=target_repo_id,
            branch=branch,
            source_commit_sha=head,
            title=title,
            body=body,
            url=path.as_uri(),
        )
        path.write_text(receipt.model_dump_json())
        return receipt

    def diff_between_commits(
        self,
        repo_id: str,
        file_path: str,
        from_sha: str,
        to_sha: str,
    ) -> str:
        _check_path(repo_id, file_path)
        repo = self.clone_or_fetch(repo_id)
        return git(
            repo,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            commit_sha(repo, from_sha),
            commit_sha(repo, to_sha),
            "--",
            file_path,
        )

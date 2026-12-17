"""Local bare repositories; each candidate edit uses a private index and ref CAS."""

import subprocess
from collections.abc import Sequence
from contextlib import AbstractContextManager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from bwd.adapters import git_worktrees
from bwd.adapters.git import commit_sha, git, git_bytes
from bwd.kernel.digests import validate_repo_id
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.errors import GitConflictError, NotFoundError
from bwd.ports.kb_git import (
    GitBlob,
    GitCommitReceipt,
    GitFileChange,
    GitTagReceipt,
    PromotionPrReceipt,
)


def _check_path(repo_id: str, path: str) -> None:
    RepoFileRef(repo_id=repo_id, path=path)
    if ".git" in path.lower().split("/"):
        raise ValueError("Git metadata cannot be edited")


def _branch(repo: Path, branch: str) -> str:
    ref = f"refs/heads/{branch}"
    git(repo, "check-ref-format", ref)
    return ref


def _resolve(repo: Path, ref: str) -> str:
    try:
        return commit_sha(repo, ref)
    except subprocess.CalledProcessError as error:
        raise NotFoundError("Unknown Git revision") from error


class LocalBareGit:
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
        return git_worktrees.enterprise_baseline(
            self.clone_or_fetch(skill_repo),
            skill_commit,
            self.clone_or_fetch(enterprise_repo),
            enterprise_ref,
            skill_id=skill_id,
            skill_dir=skill_dir,
            enterprise_repo=enterprise_repo,
        )

    def apply_diff(self, tree: Path, diff: str, allowed: Sequence[str]) -> str:
        return git_worktrees.apply_diff(tree, diff, allowed)

    def commit_files(self, tree: Path, paths: Sequence[str], message: str) -> str:
        return git_worktrees.commit_files(tree, paths, message)

    def open_worktree(self, repo_id: str, ref: str) -> AbstractContextManager[Path]:
        return git_worktrees.detached(self.clone_or_fetch(repo_id), ref)

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()

    def _repo_path(self, repo_id: str) -> Path:
        # The hosted bare repo IS the local mirror. No cached ref can go stale.
        repo = self.directory / f"{validate_repo_id(repo_id)}.git"
        if repo.is_symlink() or not (repo / "HEAD").is_file():
            raise NotFoundError("Unknown bare repository")
        return repo

    def clone_or_fetch(self, repo_id: str) -> Path:
        repo = self._repo_path(repo_id)
        if git(repo, "rev-parse", "--is-bare-repository").strip() != "true":
            raise ValueError("Expected a bare repository")
        return repo

    def resolve_commit(self, repo_id: str, ref: str) -> str:
        # Eval verifies the live candidate tag on every trial. Keep both checks
        # in one Git process, without caching repository state or tag resolution.
        repo = self._repo_path(repo_id)
        try:
            bare, sha = git(
                repo,
                "rev-parse",
                "--is-bare-repository",
                "--verify",
                "--end-of-options",
                f"{ref}^{{commit}}",
            ).splitlines()
        except subprocess.CalledProcessError as error:
            raise NotFoundError("Unknown Git revision") from error
        if bare != "true":
            raise ValueError("Expected a bare repository")
        return sha

    def read_tree(self, repo_id: str, commit_sha: str) -> dict[str, GitBlob]:
        """Read the pinned objects without checkout filters or per-file Git processes."""
        repo = self.clone_or_fetch(repo_id)
        sha = _resolve(repo, commit_sha)
        if sha != commit_sha:
            raise NotFoundError("Expected an exact Git commit object ID")
        paths = {}
        for entry in git(repo, "ls-tree", "-rz", "--full-tree", sha).split("\0"):
            if not entry:
                continue
            header, path = entry.split("\t", 1)
            mode, kind, oid = header.split()
            if ".DS_Store" in Path(path).parts:
                continue
            if kind != "blob" or mode not in ("100644", "100755"):
                raise ValueError("Expected a regular tracked KB file")
            paths[path] = oid
        ids = list(dict.fromkeys(paths.values()))
        stream = BytesIO(
            git_bytes(repo, "cat-file", "--batch", data="".join(f"{oid}\n" for oid in ids).encode())
        )
        blobs = {}
        for oid in ids:
            found, kind_bytes, size = stream.readline().split()
            if found.decode() != oid or kind_bytes != b"blob":
                raise ValueError("Unexpected object in pinned Git tree")
            blobs[oid] = GitBlob(oid, stream.read(int(size)))
            if stream.read(1) != b"\n":
                raise ValueError("Incomplete Git blob")
        return {path: blobs[oid] for path, oid in paths.items()}

    def last_file_change(
        self, repo_id: str, commit_sha: str, file_path: str
    ) -> GitFileChange | None:
        _check_path(repo_id, file_path)
        repo = self.clone_or_fetch(repo_id)
        if _resolve(repo, commit_sha) != commit_sha:
            raise NotFoundError("Expected an exact Git commit object ID")
        entry = git(repo, "log", "-1", "--format=%H%x00%B", commit_sha, "--", file_path)
        if not entry:
            return None
        sha, message = entry.split("\0", 1)
        return GitFileChange(commit_sha=sha, message=message.rstrip("\n"))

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
        *,
        expected_base_commit: str | None = None,
        base_repo_id: str | None = None,
    ) -> GitCommitReceipt:
        _check_path(repo_id, file_path)
        repo = self.clone_or_fetch(repo_id)
        ref = _branch(repo, branch)
        try:
            previous = commit_sha(repo, ref)
        except subprocess.CalledProcessError:
            previous = ""
        if base_repo_id == repo_id:
            # Create once from the exact same-repository pin, even ahead of main.
            if previous or expected_base_commit is None:
                raise GitConflictError("Expected a new branch and a pinned repository base")
            base = _resolve(repo, expected_base_commit)
        elif base_repo_id is not None:
            # A product promotion branch imports only the shared base and the public edit.
            if previous or expected_base_commit is None:
                raise GitConflictError("Promotion requires a new branch and a pinned public base")
            public = self.clone_or_fetch(base_repo_id)
            base = commit_sha(public, "refs/heads/main")
            if base == expected_base_commit:
                git(repo, "fetch", "--no-tags", "--no-write-fetch-head", str(public), base)
        else:
            base = previous or commit_sha(repo, "refs/heads/main")
        if expected_base_commit is not None and base != expected_base_commit:
            raise GitConflictError("Candidate base changed after validation")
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
        *,
        expected_head_sha: str | None = None,
    ) -> PromotionPrReceipt:
        source = self.clone_or_fetch(source_repo_id)
        target = self.clone_or_fetch(target_repo_id)
        head = commit_sha(source, _branch(source, branch))
        if expected_head_sha is not None and head != expected_head_sha:
            raise GitConflictError("Promotion head changed after validation")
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

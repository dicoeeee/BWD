"""Apply an approved Wiki draft and recover its path-specific Git receipt on retry."""

import difflib

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import GitConflictError, NotFoundError
from bwd.kernel.models.kb import KbWikiMigration as Row
from bwd.ports.kb_git import GitBlob, KbGitPort

from .ci_validator import admit
from .documents import SHARED, parse_member
from .migration_types import MigrationDetail, MigrationView

BRANCH = "candidate/wiki"


def target(git: KbGitPort, row: Row) -> tuple[str, dict[str, GitBlob]]:
    try:
        head = git.resolve_commit(row.target_repo_id, "refs/heads/" + (row.target_branch or BRANCH))
    except NotFoundError:
        head = git.resolve_commit(row.target_repo_id, "refs/heads/main")
    return head, git.read_tree(row.target_repo_id, head)


def detail(
    git: KbGitPort, row: Row, who: TrustedCallerIdentity, view: MigrationView
) -> MigrationDetail:
    commit, tree = target(git, row)
    path = row.target_file_path
    current = tree.get(path)
    if current:
        member = parse_member(path, current)
        if (
            not member
            or member.node_id != row.target_node_id
            or not who.can_read(member.fields.access_scope)
        ):
            raise NotFoundError("Migration target not found")
    text = current.content.decode() if current else None
    lines = difflib.unified_diff(
        (text or "").splitlines(keepends=True),
        row.draft_markdown.splitlines(keepends=True),
        fromfile="a/" + path if current else "/dev/null",
        tofile="b/" + path,
    )
    return MigrationDetail(
        **view.model_dump(),
        current_commit=commit,
        current_blob_sha=current.blob_sha if current else None,
        current_markdown=text,
        diff="".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in lines
        ),
    )


def validate_draft(git: KbGitPort, row: Row, tree: dict[str, GitBlob]) -> None:
    tree[row.target_file_path] = GitBlob("pending", row.draft_markdown.encode())
    shared = git.read_tree(SHARED, git.resolve_commit(SHARED, "refs/heads/main"))
    admit({SHARED: shared, row.target_repo_id: tree})


def _applied_commit(
    db: Session, git: KbGitPort, row: Row, head: str, blob_sha: str, message: str
) -> str | None:
    writer = git.last_file_change(row.target_repo_id, head, row.target_file_path)
    if writer is None:
        return None
    if writer.message == message:
        return writer.commit_sha
    if blob_sha != row.last_applied_blob_sha:
        return None
    # An unchanged re-import may reuse the verified receipt of a previous approval.
    return db.scalar(
        select(Row.last_applied_commit)
        .where(
            Row.target_repo_id == row.target_repo_id,
            Row.target_file_path == row.target_file_path,
            Row.last_applied_commit == writer.commit_sha,
            Row.last_applied_blob_sha == blob_sha,
            Row.review_status == "approved",
        )
        .limit(1)
    )


def reconcile(
    db: Session, git: KbGitPort, row: Row, head: str, existing: GitBlob | None, message: str
) -> bool:
    """Return True when the current target already has a receipt or a conflicting change."""
    if existing and existing.content == row.draft_markdown.encode():
        commit = _applied_commit(db, git, row, head, existing.blob_sha, message)
        if commit is not None:
            row.last_applied_commit = commit
            row.last_applied_blob_sha = existing.blob_sha
            row.updated_at = func.clock_timestamp()
            return True
    elif (existing.blob_sha if existing else None) == row.last_applied_blob_sha:
        return False
    row.review_status = "conflict"
    row.updated_at = func.clock_timestamp()
    return True


def apply_draft(db: Session, git: KbGitPort, row: Row) -> None:
    message = f"Apply Wiki review {row.migration_id}"
    head, tree = target(git, row)
    if reconcile(db, git, row, head, tree.get(row.target_file_path), message):
        return
    validate_draft(git, row, tree)
    try:
        saved = git.commit_candidate_edit(
            row.target_repo_id,
            row.target_branch or BRANCH,
            row.target_file_path,
            row.draft_markdown,
            row.last_applied_blob_sha,
            message,
            expected_base_commit=head,
        )
    except GitConflictError:
        # A change to another file leaves this vote pending for the next worker scan.
        head, tree = target(git, row)
        reconcile(db, git, row, head, tree.get(row.target_file_path), message)
        return
    row.last_applied_commit, row.last_applied_blob_sha = saved.commit_sha, saved.blob_sha
    row.updated_at = func.clock_timestamp()

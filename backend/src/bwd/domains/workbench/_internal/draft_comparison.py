"""Compare the two proposed file contents. Each patch is applied only to its own pinned checkout."""

from difflib import unified_diff

from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.skills import relative_path
from bwd.ports.kb_git import KbGitPort


def contents(
    git: KbGitPort, repo: str, base: str, patch: str, changed: list[str], paths: list[str]
) -> dict[str, str]:
    with git.open_worktree(repo, base) as tree:
        git.apply_diff(tree, patch, changed)
        result = {}
        for name in paths:
            path = tree / relative_path(name)
            if path.resolve() != path or (
                path.exists() and (not path.is_file() or path.stat().st_size > 128000)
            ):
                raise ValueError("Target cannot be compared as a text file")
            result[name] = path.read_text() if path.exists() else ""
        return result


def compare(
    git: KbGitPort, repo: str, before: tuple[str, str, list[str]], after: tuple[str, str, list[str]]
) -> str | None:
    paths = sorted(set(before[2]) | set(after[2]))
    try:
        old = contents(git, repo, *before, paths)
        new = contents(git, repo, *after, paths)
    except (ValueError, OSError, ConflictError, NotFoundError):
        return None
    lines = []
    for path in paths:
        for line in unified_diff(
            old[path].splitlines(True), new[path].splitlines(True), "a/" + path, "b/" + path
        ):
            lines.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(lines)

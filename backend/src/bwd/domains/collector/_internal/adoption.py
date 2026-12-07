"""Compare the signed edits in candidate files, scoped by repository."""

import ast
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher

from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.enums import PostAdoptionLabel as Label

type LineEdit = tuple[int, str]
type Changes = dict[RepoFileRef, tuple[LineEdit, ...]]


def _git_path(value: str) -> str:
    value = value.partition("\t")[0]
    if value.startswith('"'):
        # Git quotes non-ASCII path bytes using C-style octal escapes.
        try:
            quoted = ast.literal_eval(value)
            if isinstance(quoted, str):
                value = quoted.encode("latin1").decode("utf-8")
        except (SyntaxError, ValueError, UnicodeError):
            return ""
    return value[2:] if value.startswith(("a/", "b/")) else ""


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def _file_edits(patch: str) -> Iterator[tuple[str, tuple[LineEdit, ...]]]:
    path = ""
    lines: list[LineEdit] = []
    old_line = 0
    old_left = new_left = 0
    saw_header = False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            if path:
                yield path, tuple(lines)
            lines, saw_header = [], False
            old_left = new_left = 0
            _, marker, path = line.rpartition(" b/")
            if not marker:
                path = ""
        elif hunk := _HUNK.match(line):
            old_line = int(hunk[1])
            old_left, new_left = int(hunk[2] or 1), int(hunk[3] or 1)
            # Anchor insertions before the next baseline line. Git's -N,0 means after N.
            if old_left == 0:
                old_line += 1
        elif line.startswith(r"\ No newline") and lines:
            lines.append((lines[-1][0], line))
        elif old_left or new_left:
            # File contents can themselves start with "--- " or "+++ ".
            if line.startswith(("+", "-")):
                lines.append((old_line, line))
            if old_left and line.startswith(("-", " ")):
                old_line += 1
                old_left -= 1
            new_left -= int(new_left > 0 and line.startswith(("+", " ")))
        elif line.startswith("--- "):
            if saw_header and path:
                yield path, tuple(lines)
                lines = []
            path, saw_header = _git_path(line[4:]), True
        elif line.startswith("+++ "):
            path = _git_path(line[4:]) or path  # /dev/null for deletions
    if path:
        yield path, tuple(lines)


def edits_by_file(
    patch: str,
    refs: Iterable[RepoFileRef],
    default_repo: str,
    repos: Iterable[str] = (),
) -> Changes:
    """Use the manifest for repo ownership. Ambiguous same-name patches stay unscored."""
    known = set(refs)
    owners = {default_repo, *repos}
    result: Changes = {ref: () for ref in known}
    for path, edits in _file_edits(patch):
        matches = [ref for ref in known if f"{ref.repo_id}/{ref.path}" == path]
        if not matches:
            matches = [ref for ref in known if ref.path == path]
        if len(matches) > 1:
            continue
        if matches:
            ref = matches[0]
        elif len(owners) == 1:
            ref = RepoFileRef(repo_id=default_repo, path=path)
        else:
            qualified = [repo for repo in owners if path.startswith(repo + "/")]
            if len(qualified) != 1:
                # Unqualified edits without a manifest cannot be attributed to a repository.
                return {}
            ref = RepoFileRef(repo_id=qualified[0], path=path.removeprefix(qualified[0] + "/"))
        result[ref] = (*result.get(ref, ()), *edits)
    return result


@dataclass(frozen=True)
class Adoption:
    label: Label
    similarity: float | None = None


def classify_adoption(
    *,
    extracted: bool,
    advised: bool,
    state: str,
    clicked: bool,
    reverted: bool,
    complete: bool,
    candidate: Changes,
    human: Changes,
) -> Adoption:
    if not extracted or advised:
        return Adoption(Label.N_A)
    if state != "merged":
        return Adoption(Label.NO_FOLLOWUP)
    if reverted or not complete or not candidate or not human:
        return Adoption(Label.N_A)
    overlap = candidate.keys() & human.keys()
    if not overlap:
        return Adoption(Label.N_A if clicked else Label.SUSPECTED_REPLACED, 0.0)
    if not all(candidate.values()) or any(not human[key] for key in overlap):
        return Adoption(Label.N_A)
    # Compare edits at their failed_sha positions, independent of context and new-side offsets.
    # A material edit in even one candidate file prevents a high-confidence match.
    scores = [
        SequenceMatcher(None, edits, human.get(ref, ()), autojunk=False).ratio()
        for ref, edits in candidate.items()
    ]
    score = sum(scores) / len(scores)
    if score == 1:
        return Adoption(Label.ACCEPTED_CLICK if clicked else Label.SUSPECTED_MANUAL_ADOPT, score)
    return Adoption(Label.SUSPECTED_HUMAN_MODIFIED, score)

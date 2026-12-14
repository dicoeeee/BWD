"""Read both sides of a change without materializing or importing either tree."""

import ast
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
SOURCES = ("backend/src/", "backend/tests/", "scripts/")
DIFF = ("diff", "--no-renames", "--no-ext-diff", "--no-textconv")


def git(root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "--no-optional-locks", "--literal-pathspecs", *args],
        cwd=root,
        capture_output=True,
    )
    if proc.returncode:
        raise ValueError(proc.stderr.decode(errors="replace") or f"git {args[0]} failed")
    return proc.stdout


def paths(root: Path, *args: str) -> set[str]:
    return {os.fsdecode(item) for item in git(root, *args).split(b"\0") if item}


def documentation(path: str) -> bool:
    return path in {"README.md", "AGENTS.md"} or (
        path.startswith(("docs/", "tasks/", "01_phase1_design/")) and path.endswith(".md")
    )


def source(path: str) -> bool:
    return path.startswith(SOURCES) and path.endswith(".py")


@dataclass
class Diff:
    root: Path
    baseline: str
    paths: list[str]
    excluded: list[str]

    @property
    def relevant(self) -> list[str]:
        return [p for p in self.paths if p not in self.excluded]

    def trees(self, warnings: list[str]) -> tuple[dict[str, ast.Module], dict[str, ast.Module]]:
        def parse(tree: dict[str, ast.Module], revision: str, name: str, data: bytes) -> None:
            try:
                tree[name] = ast.parse(data, name)
            except (SyntaxError, ValueError, UnicodeError) as exc:
                warnings.append(f"ANALYSIS_FAILED {revision} {name} {type(exc).__name__}: {exc}")

        current: dict[str, ast.Module] = {}
        files = paths(self.root, "ls-files", "-z", "-co", "--exclude-standard", "--", *SOURCES)
        for name in sorted(files):
            path = self.root / name
            if not source(name) or not path.exists():
                continue
            if path.resolve() != path:
                raise ValueError(f"unbounded symlink {name}")
            parse(current, "current", name, path.read_bytes())
        previous = current.copy()
        tracked = paths(self.root, "ls-tree", "-rz", "--name-only", self.baseline, "--", *SOURCES)
        for name in self.relevant:
            if source(name):
                previous.pop(name, None)
                if name in tracked:
                    blob = git(self.root, "show", f"{self.baseline}:{name}")
                    parse(previous, "base", name, blob)
        return previous, current

    def lines(self, path: str) -> tuple[list[range], list[range]]:
        patch = git(self.root, *DIFF, "-U0", self.baseline, "--", path)
        before, after = [], []
        for old, removed, new, added in HUNK.findall(patch):
            if removed != b"0":
                before.append(range(int(old), int(old) + int(removed or b"1")))
            if added != b"0":
                after.append(range(int(new), int(new) + int(added or b"1")))
        return before, after


class BaselineError(ValueError):
    """No commit pair is available to compare."""


def inspect_diff(root: Path, ref: str = "") -> Diff:
    def revision(value: str) -> str:
        return (
            git(root, "rev-parse", "--verify", "--end-of-options", value + "^{commit}")
            .decode()
            .strip()
        )

    try:
        head = revision("HEAD")
        base = git(root, "merge-base", head, revision(ref)).decode().strip() if ref else head
    except (OSError, ValueError) as exc:
        raise BaselineError(str(exc)) from exc
    # Disable rename folding so deletion and addition are independent analysis roots.
    changed = paths(root, *DIFF, "--name-only", "-z", base, "--")
    changed |= paths(root, *DIFF, "--cached", "--name-only", "-z", base, "--")
    changed |= paths(root, "ls-files", "--others", "--exclude-standard", "-z")
    return Diff(root, base, sorted(changed), sorted(p for p in changed if documentation(p)))


def renamed_pairs(diff: Diff) -> dict[str, str]:
    records = git(
        diff.root,
        "diff",
        "--no-ext-diff",
        "--name-status",
        "-z",
        "--find-renames",
        "--diff-filter=R",
        diff.baseline,
        "--",
    ).split(b"\0")
    return {
        os.fsdecode(a): os.fsdecode(b) for a, b in zip(records[1::3], records[2::3], strict=True)
    }

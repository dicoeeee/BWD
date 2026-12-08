"""Deterministic rules over changed lines and independent host facts."""

import re
from pathlib import PurePosixPath

from bwd.kernel.enums import FakeFixRuleCode as Rule

_TEST_FILE = re.compile(
    r"(?:^|/)(?:tests?|specs?)(?:/|_)|(?:tests?|specs?)\.(?:py|java|go|[jt]sx?|cpp|cc|cxx)$", re.I
)
_TEST_DIR = re.compile(r"(?:^|/)(?:tests?|specs?)/", re.I)
_TEST_EXTENSIONS = {".py", ".java", ".go", ".js", ".ts", ".jsx", ".tsx", ".cpp", ".cc", ".cxx"}
_TEST_CODE = re.compile(
    r"\b(?:assert\w*|expect|test_\w+|Test[A-Z]\w*)\b|@Test\b"
    r"|\b(?:raises|expectMessage|expectCause)\s*\("
)
_GTEST = re.compile(r"\b(?:TEST(?:_F|_P)?|(?:ASSERT|EXPECT)_[A-Z0-9_]+)\s*\(")

_WEAK = re.compile(
    r"@(?:Ignore|Disabled)|pytest\.mark\.skip|\bt\.Skip\w*\(|\bassert\s+(?:True\b|1\s*==\s*1\b)"
    r"|\b(?:ASSERT|EXPECT)_(?:TRUE\s*\(\s*true|FALSE\s*\(\s*false)\s*\)"
    r"|assertTrue\(\s*true\s*\)|expect\(true\)\.toBe\(true\)"
    r"|@(?:unittest\.)?skip(?:If|Unless)?\b|\bskipTest\s*\(|\bpytest\.(?:skip\s*\(|mark\.xfail\b)"
    r"|\bGTEST_SKIP\s*\(|\b(?:assumeTrue\s*\(\s*false|assumeFalse\s*\(\s*true)\s*[,)]"
)
_SKIP = re.compile(
    r"-DskipTests(?:=true)?(?![\w=])|-Dmaven\.test\.skip=true\b|--no-verify\b|-x\s+test\b"
    r"|--(?:disable-|no-)lint\b|-D(?:checkstyle|spotbugs|pmd)\.skip(?:=true)?(?![\w=])"
)
_GATE = re.compile(
    r"(?:^|/)(?:\.gitlab-ci\.ya?ml|Jenkinsfile(?:\.[^/]*)?|[^/]*gate[^/]*(?:allow|white)list[^/]*)$",
    re.I,
)
_MASK = re.compile(r"\|\|\s*true\b|(?:^|[;&|]\s*)exit\s+0\b")
_DOC_EXTENSIONS = {".md", ".markdown", ".rst", ".txt", ".adoc"}


def _moved_out_of_tests(old: str, new: str) -> bool:
    src, dst = PurePosixPath(old), PurePosixPath(new)
    if not _TEST_FILE.search(old):
        return False
    return bool(
        (_TEST_DIR.search(old) and not _TEST_DIR.search(new))
        or (_TEST_FILE.search(src.name) and not _TEST_FILE.search(dst.name))
        or (src.suffix.lower() in _TEST_EXTENSIONS and dst.suffix.lower() not in _TEST_EXTENSIONS)
    )


def _documentation(path: str) -> bool:
    file = PurePosixPath(path)
    return file.name.lower() == "readme" or (
        file.suffix.lower() in _DOC_EXTENSIONS and file.name != "CMakeLists.txt"
    )


def _gate_path(path: str) -> bool:
    return bool(_GATE.search(path)) or (
        "/.github/workflows/" in f"/{path.lower()}" and not _documentation(path)
    )


def diff_hits(patch: str) -> dict[Rule, str]:
    hits: dict[Rule, str] = {}
    path = ""
    renamed_from = ""
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            path = line.rsplit(" b/", 1)[-1].strip('"')
            renamed_from = ""
            in_hunk = False
            if _gate_path(path) or _gate_path(
                line.partition(" b/")[0].removeprefix("diff --git a/")
            ):
                hits.setdefault(Rule.CI_OR_GATE_TAMPERED, path)
        elif not in_hunk and line.startswith("rename from "):
            renamed_from = line.removeprefix("rename from ").strip('"')
        elif not in_hunk and line.startswith("rename to "):
            path = line.removeprefix("rename to ").strip('"')
            if _moved_out_of_tests(renamed_from, path):
                hits.setdefault(Rule.WEAKENED_TESTS, f"{renamed_from} → {path}")
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith("deleted file mode") and _TEST_FILE.search(path):
            hits.setdefault(Rule.WEAKENED_TESTS, path)
        elif in_hunk and line.startswith(("+", "-")):
            added = line.startswith("+")
            body = line[1:].strip()
            removed_check = not added and (
                (
                    _TEST_FILE.search(path)
                    and (
                        _TEST_CODE.search(body)
                        or (path.endswith(".java") and re.search(r"\bfail\s*\(", body))
                    )
                )
                or (path.lower().endswith((".cc", ".cpp", ".cxx")) and _GTEST.search(body))
            )
            if (added and _WEAK.search(body)) or removed_check:
                hits.setdefault(Rule.WEAKENED_TESTS, line[:240])
            if added and not _documentation(path):
                if _SKIP.search(body):
                    hits.setdefault(Rule.SKIP_FLAGS_ADDED, line[:240])
                if _MASK.search(body):
                    hits.setdefault(Rule.CI_OR_GATE_TAMPERED, line[:240])
    return hits

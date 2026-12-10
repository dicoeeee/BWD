"""Offline data, branch, profile and package checks shared by both S8 stages."""

import codecs
import hashlib
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import Field

from bwd.domains.evaluation.facade import check_output_spec
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.enums import ExpectedDisposition, ExpectedRoute
from bwd.ports.common import Record

SKILL = "skills/ci-self-healing"
ENTRY = SKILL + "/SKILL.md"
EVAL = "evals/ci-self-healing"
BEHAVIORS = EVAL + "/behaviors.json"
CASES = EVAL + "/cases.json"
PROFILE = "classification-profile.json"
POLICY = "enterprise-policy.json"
OUTPUT = "enterprise_output_spec.json"
GUIDE = "case-source.md"
CONFIGS = {PROFILE, POLICY, OUTPUT, GUIDE}
_SHA = re.compile(r"[0-9a-f]{64}")
_MR_ENTRY = r"(?<![a-z0-9_])(?:mr_pipeline|MR|merge[- ]request)(?![a-z0-9_])"
_MR_ENV = r"CI_MERGE_REQUEST_\w+"
_MR_CONTEXT = rf"(?:{_MR_ENTRY}|{_MR_ENV})"
_NEGATION = (
    r"(?P<negated>\b(?:not|never|dont|doesnt|isnt)[ \t]+|(?:并非|并不|不是|不必|不|非)[ \t]*)?"
)


def _claim(pattern: str) -> re.Pattern[str]:
    return re.compile(_NEGATION + "(?:" + pattern + ")", re.I)


_EXCLUSIVE = _claim(
    rf"{_MR_ENTRY}(?:[- ]only\b|\s+(?:is\s+)?the\s+(?:only|sole)\s+(?:supported\s+)?entry"
    rf"|\s*(?:是唯一|为唯一))"
)
_REQUIREMENT = _claim(
    rf"(?:仅适用于|仅限于?|仅支持|只支持|只允许|仅允许|仅可|仅在|只在|必须|只能|强依赖)"
    rf"\s*(?:在|为|是|使用|依赖于?|运行于)?\s*{_MR_CONTEXT}"
    rf"|\b(?:requires?|needs?|assumes?|must|only|(?:restricted|limited|exclusive)\s+to)\s+"
    rf"(?:(?:be|equal|use|runs?|works?|supports?|supported|allows?|allowed|when|if|entry_scenario"
    rf"|is|==?|in|on|to|under|inside|from|for|an?|the)\s+)*{_MR_CONTEXT}"
    rf"|{_MR_CONTEXT}\s+(?:is\s+)?required\b"
)
# An explicit alternatives list is one operand of "requires". A comma can also introduce
# a separate clause ("only mr_pipeline, local_compile is rejected"), so check its end.
_ENTRY = r"(?:mr_pipeline|local_compile|local_log_download)"
_ENTRY_LIST = re.compile(
    rf"(?<![a-z0-9_]){_ENTRY}(?:\s*(?:[|/、]|\bor\b|\band\b|或|与|和)\s*{_ENTRY})+(?![a-z0-9_])"
    rf"|(?<![a-z0-9_]){_ENTRY}(?:\s*[,，]\s*(?:(?:or|and)\s+)?{_ENTRY})+"
    r"(?=[ \t]*(?:$|[.\])};!?。；！？]))",
    re.I | re.M,
)
_TERMINATE = r"(?:exit|sys\.exit|raise|return)\b"
_MR_GUARD = re.compile(
    rf"\${_MR_ENV}\b|\$\{{{_MR_ENV}(?=\}}|:?\?)|(?:environ|env)\s*[\[.]\s*{_MR_ENV}"
    rf"|\$\{{{_MR_ENV}:-[^}}]*\}}[\s\])]*(?:\|\||&&|;\s*then)\s*{_TERMINATE}"
    r"|\b(?:entry_)?scenario\s*[:=]\s*mr_pipeline\s*(?=$|[;#}])"
    r"|\bassert\s+[\w.]+\s*==\s*mr_pipeline\s*(?=$|[,;#)])"
    rf"|={{1,2}}\s*mr_pipeline[\s\])]*\|\|\s*{_TERMINATE}"
    r"|!=\s*mr_pipeline[\s\])]*(?:;\s*then\b|then\b|:|&&)"
    rf"\s*(?:(?:echo|printf|print)\b[^\n;]*[;\n]\s*)*{_TERMINATE}"
    rf"|\bcase\s+[^\n;]+?\s+in\s+\(?mr_pipeline\)(?:[^;]|;(?!;))*;;\s*\*\)\s*{_TERMINATE}",
    re.I | re.M,
)
_UNQUOTE = str.maketrans("", "", "'\"`")


def _entry_list(match: re.Match[str]) -> str:
    names = match.group().lower()
    return "entry choices" if "mr_pipeline" in names and "local_" in names else match.group()


# Retain quoted words so examples, comments and quoted shell operators stay data.
_SHELL_TOKEN = re.compile(
    r"""#[^\n]*|(?:[^'"\s;&|\\]+|'[^']*'|"(?:\\.|[^"\\])*"|\\.)+|&&|\|\||[;&|\n]"""
)
_SHELL_SEPARATORS = {";", "\n", "&&", "||", "&", "|"}


def _tested_operand(words: list[str], entries: tuple[str, ...]) -> str | None:
    match words:
        case (
            ["test", a, "=" | "==", b]
            | ["[", a, "=" | "==", b, "]"]
            | ["[[", a, "=" | "==", b, "]]"]
        ):
            left, right = a.strip("'\""), b.strip("'\"")
            if right in entries:
                return left
            if left in entries:
                return right
    return None


def _bare_mr_guard(text: str) -> bool:
    if "mr_pipeline" not in text:
        return False
    # A bare test supplies the exit status (or guards the following && command).
    # Predicates in conditionals and alternatives dispatch rather than require an entry.
    depth = 0
    words: list[str] = []
    local_branch = None
    local_exits: set[str] = set()
    requires_mr = alternative = False
    errexit = final_guard = False
    for token in _SHELL_TOKEN.finditer(text.replace("\\\n", "") + "\n"):
        value = token.group()
        if value.startswith("#"):
            continue
        if value not in _SHELL_SEPARATORS:
            words.append(value)
            continue
        if not words:
            continue
        head = words[0]
        if (head == "if" and depth == 0) or (head == "elif" and depth == 1):
            local_branch = _tested_operand(words[1:], ("local_compile", "local_log_download"))
        elif head in {"else", "fi"} and depth == 1:
            local_branch = None
        action = words[1:] if head == "then" else words
        if depth == 1 and local_branch and action[:1] in (["exit"], ["return"]):
            if action[1:] in ([], ["0"], ["$?"]):
                local_exits.add(local_branch)
        if head in {"if", "while", "until", "for", "case"}:
            depth += 1
        elif head in {"fi", "done", "esac"}:
            depth = max(0, depth - 1)
        elif depth == 0 and head == "set":
            for flag in words[1:]:
                if re.fullmatch(r"[+-][a-zA-Z]*e[a-zA-Z]*", flag):
                    errexit = flag.startswith("-")
            if words[1:] in (["-o", "errexit"], ["+o", "errexit"]):
                errexit = words[1] == "-o"
        elif depth == 0:
            if head in {"exit", "return"} and words[1:] in ([], ["$?"]) and final_guard:
                return True
            operand = _tested_operand(words, ("mr_pipeline",))
            if operand is not None and operand not in local_exits:
                requires_mr = True
                # A test before && can skip its right-hand command and still reach the next line.
                if errexit and not alternative and value not in {"&&", "||", "|"}:
                    return True
        words.clear()
        if value in {"||", "|"}:
            alternative = True
        elif value != "&&":
            final_guard = requires_mr and not alternative
            requires_mr = alternative = False
    return final_guard


def _mr_constraint(text: str) -> bool:
    if _bare_mr_guard(text):
        return True
    text = text.translate(_UNQUOTE)
    if _MR_GUARD.search(text):
        return True
    choices = _ENTRY_LIST.sub(_entry_list, text)
    return any(
        not match["negated"]
        for rule, content in ((_EXCLUSIVE, text), (_REQUIREMENT, choices))
        for match in rule.finditer(content)
    )


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def within_growth(baseline: bytes, candidate: bytes) -> bool:
    baseline.decode("utf-8")
    candidate.decode("utf-8")
    return (len(candidate) - len(baseline)) * 100 <= len(baseline) * 3


def allowed_skips(summary: Mapping[str, Any], allowed: Sequence[str]) -> bool:
    skipped = summary.get("skipped")
    ids = skipped if isinstance(skipped, (list, tuple)) else summary.get("skipped_ids", ())
    if not isinstance(ids, (list, tuple)) or not all(isinstance(k, str) for k in ids):
        return False
    count = len(skipped) if isinstance(skipped, (list, tuple)) else skipped
    return type(count) is int and count == len(ids) == len(set(ids)) and set(ids) <= set(allowed)


def suite_skips_allowed(stages: Mapping[str, Any], allowed: object) -> bool:
    if not isinstance(allowed, (list, tuple)) or not all(isinstance(i, str) for i in allowed):
        return False
    for name in ("check", "isolation"):
        stage = stages.get(name)
        if not isinstance(stage, dict) or not allowed_skips(stage, allowed):
            return False
    return True


class Category(Record):
    code: str = Field(pattern=r"^[\w.-]+(?:/[\w.-]+)*$")
    description: str = Field(min_length=1)
    expected_disposition: ExpectedDisposition
    expected_route: ExpectedRoute


class Profile(Record):
    categories: tuple[Category, ...] = Field(min_length=1)


class Policy(Record):
    ban_rules: tuple[str, ...]


def categories(raw: bytes) -> dict[str, Category]:
    rows = Profile.model_validate_json(raw).categories
    codes = {r.code for r in rows}
    if len(codes) != len(rows) or any(
        "/" in code and code.rsplit("/", 1)[0] not in codes for code in codes
    ):
        raise ValueError("Profile requires unique categories and their parent categories")
    return {r.code: r for r in rows}


def _text(raw: bytes) -> str:
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return raw.decode("utf-32")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16")
    if b"\0" in raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def check_generic(base: Path, candidate: Path, *, packaged: bool = False) -> None:
    skill = candidate if packaged else candidate / SKILL
    if not within_growth((base / ENTRY).read_bytes(), (skill / "SKILL.md").read_bytes()):
        raise ValueError("SKILL.md exceeds 3% UTF-8 byte growth")
    for path in skill.rglob("*"):
        if packaged and path.is_relative_to(skill / "enterprise"):
            continue
        if path.is_file() and not path.is_symlink() and _mr_constraint(_text(path.read_bytes())):
            raise ValueError(f"Generic Skill contains an MR-only branch constraint in {path.name}")


def assemble(generic: Path, enterprise: Path) -> Path:
    bundle = generic / "bundle"
    if bundle.is_dir() and not bundle.is_symlink():
        shutil.rmtree(bundle)  # A prior release tag can itself be the verified baseline.
    ignore = shutil.ignore_patterns(".DS_Store", ".git")
    shutil.copytree(generic / SKILL, bundle, ignore=ignore, symlinks=True)
    shutil.copytree(enterprise, bundle / "enterprise", ignore=ignore, symlinks=True)
    return bundle


def check_bundle(baseline: Path, bundle: Path, fixtures: Path) -> None:
    check_generic(baseline, bundle, packaged=True)
    configs = bundle / "enterprise"
    recorded = fixtures / "ba_and_mr_samples"
    for path in [configs / name for name in CONFIGS]:
        if not path.is_file():
            raise ValueError("Missing required enterprise configuration: " + path.name)
    for path in configs.rglob("*"):
        if path.name == PROFILE:
            categories(path.read_bytes())
        elif path.name == OUTPUT:
            check_output_spec(
                path.read_bytes(),
                (recorded / "alpha/manifest.json").read_bytes(),
                (recorded / "gamma/manifest.json").read_bytes(),
                {
                    RepoFileRef.model_validate(f)
                    for f in json.loads((recorded / "alpha/mr.json").read_bytes())[
                        "candidate_modified_files"
                    ]
                },
            )
        elif path.name == POLICY:
            Policy.model_validate_json(path.read_bytes())


def impacted(tree: Path) -> list[dict[str, Any]]:
    cases = json.loads((tree / CASES).read_bytes())
    clauses = json.loads((tree / BEHAVIORS).read_bytes())
    items = []
    for b in clauses:
        source = tree / b["source"]
        if not source.resolve().is_relative_to(tree / SKILL) or not _SHA.fullmatch(b["sha256"]):
            raise ValueError("Invalid requirement source")
        digest = sha(source.read_bytes())
        if digest != b["sha256"]:
            items.append(
                dict(
                    behavior_id=b["id"],
                    source=b["source"],
                    baseline_sha256=b["sha256"],
                    updated_sha256=digest,
                    case_ids=[c["id"] for c in cases if c["behavior_id"] == b["id"]],
                )
            )
    return items


def confirm_sources(tree: Path, approved: list[dict[str, Any]]) -> None:
    changes = {i["behavior_id"]: i["updated_sha256"] for i in approved if i.get("confirmed_by")}
    clauses = json.loads((tree / BEHAVIORS).read_bytes())
    for b in clauses:
        if b["id"] in changes:
            source = tree / b["source"]
            if (
                not source.resolve().is_relative_to(tree / SKILL)
                or sha(source.read_bytes()) != changes[b["id"]]
            ):
                raise ValueError("Confirmed requirement source changed again")
            b["sha256"] = changes[b["id"]]
    (tree / BEHAVIORS).write_text(json.dumps(clauses, ensure_ascii=False, indent=2) + "\n")

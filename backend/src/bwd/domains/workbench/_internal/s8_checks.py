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
from bwd.kernel.skills import check_tree_path, relative_path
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
_MR_ONLY = re.compile(r"\bMR[- ]only\b|仅适用于\s*MR\b", re.I)
_BARE_MR_ENV = re.compile(
    r"(?<!\\)\$(?:CI_MERGE_REQUEST_\w+\b|\{CI_MERGE_REQUEST_\w+(?=\}|:\?|\?))"
)
_MR_GUARD = re.compile(r"""^\s*(?:if|elif)\s+\[\[?\s+-n\s+["']?\$\{(CI_MERGE_REQUEST_\w+):-\}""")
_NEGATED = re.compile(r"(?:\bnot|\bnever|并非|不是|非)\s*$", re.I)


def _mr_constraint(text: str) -> bool:
    """Flag explicit restrictions and expansions without a default or presence guard."""
    guarded = None
    for line in text.splitlines():
        if re.match(r"\s*(?:else|elif|fi)\b", line):
            guarded = None
        if any(not _NEGATED.search(line[: m.start()]) for m in _MR_ONLY.finditer(line)):
            return True
        if line.lstrip().startswith("#"):
            continue
        if match := _MR_GUARD.match(line):
            guarded = match[1]
        for ref in _BARE_MR_ENV.finditer(line):
            if ref.group().lstrip("${") != guarded:
                return True
        if re.search(r";\s*fi\b", line):
            guarded = None
    return False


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


def check_entry_size(base: Path, candidate: Path) -> None:
    if not within_growth((base / "SKILL.md").read_bytes(), (candidate / "SKILL.md").read_bytes()):
        raise ValueError("SKILL.md exceeds 3% UTF-8 byte growth")


def check_generic(
    base: Path, candidate: Path, *, skill_dir: str = SKILL, multi_entry: bool = True
) -> None:
    check_tree_path(base, skill_dir)
    check_tree_path(candidate, skill_dir)
    skill = candidate / skill_dir
    check_entry_size(base / skill_dir, skill)
    if multi_entry:
        for path in sorted(skill.rglob("*")):
            if path.is_file() and _mr_constraint(_text(path.read_bytes())):
                raise ValueError(
                    f"Generic Skill contains an MR-only branch constraint in {path.name}"
                )


def check_enterprise_tree(enterprise: Path) -> None:
    if any(path.is_symlink() for path in enterprise.rglob("*")):
        raise ValueError("Symbolic link under enterprise configuration directory")


def assemble(generic: Path, enterprise: Path, *, skill_dir: str = SKILL) -> Path:
    check_tree_path(generic, skill_dir)
    check_enterprise_tree(enterprise)
    bundle = generic / "bundle"
    if bundle.is_symlink():
        raise ValueError("Symbolic link at enterprise package root")
    if bundle.is_dir():
        shutil.rmtree(bundle)  # A prior release tag can itself be the verified baseline.
    ignore = shutil.ignore_patterns(".DS_Store", ".git")
    shutil.copytree(generic / skill_dir, bundle, ignore=ignore)
    shutil.copytree(enterprise, bundle / "enterprise", ignore=ignore)
    return bundle


def check_bundle(configs: Path, fixtures: Path, *, layered: bool) -> None:
    recorded = fixtures / "ba_and_mr_samples"
    if layered:
        for name in sorted(CONFIGS):
            if not (configs / name).is_file():
                raise ValueError("Missing required enterprise configuration: " + name)
    for path in sorted(configs.rglob("*")):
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


def requirement_source(tree: Path, skill_dir: str, value: str) -> Path:
    source = tree / relative_path(value)
    if not source.is_relative_to(tree / skill_dir) or source.resolve() != source:
        raise ValueError("Invalid requirement source")
    return source


def impacted(tree: Path, skill_dir: str, eval_dir: str) -> list[dict[str, Any]]:
    cases = json.loads((tree / eval_dir / "cases.json").read_bytes())
    clauses = json.loads((tree / eval_dir / "behaviors.json").read_bytes())
    items = []
    for b in clauses:
        source = requirement_source(tree, skill_dir, b["source"])
        if not _SHA.fullmatch(b["sha256"]):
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


def confirm_sources(
    tree: Path, approved: list[dict[str, Any]], skill_dir: str, eval_dir: str
) -> None:
    changes = {i["behavior_id"]: i["updated_sha256"] for i in approved if i.get("confirmed_by")}
    catalog = tree / eval_dir / "behaviors.json"
    clauses = json.loads(catalog.read_bytes())
    for b in clauses:
        if b["id"] in changes:
            source = requirement_source(tree, skill_dir, b["source"])
            if sha(source.read_bytes()) != changes[b["id"]]:
                raise ValueError("Confirmed requirement source changed again")
            b["sha256"] = changes[b["id"]]
    catalog.write_text(json.dumps(clauses, ensure_ascii=False, indent=2) + "\n")

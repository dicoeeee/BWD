import hashlib
import subprocess
from pathlib import Path

import pytest

from bwd.kernel.digests import (
    compute_lineage_id,
    compute_tree_digest,
    parse_node_ref,
    validate_access_scope,
    validate_repo_id,
)


def sha(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def test_tree_order_bytes_modes_and_exclusions(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a/.git").mkdir()
    for name, contents, mode in [
        ("a/中文", "源码", 0o755),
        ("a.txt", "first", 0o644),
        ("a/.git/config", "ignored", 0o600),
        ("a/.DS_Store", "ignored", 0o644),
        (".DS_Store", "ignored", 0o644),
    ]:
        path = tmp_path / name
        path.write_text(contents)
        path.chmod(mode)
    expected = sha(f"a.txt\t644\t{sha('first')}\na/中文\t755\t{sha('源码')}\n")
    assert compute_tree_digest(tmp_path) == expected
    (tmp_path / "a/中文").chmod(0o644)
    assert compute_tree_digest(tmp_path) != expected


def test_tracked_subtree_ignores_untracked_files(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "tracked").write_text("a")
    subprocess.run(["git", "-C", tmp_path, "add", "."], check=True)
    digest = compute_tree_digest(skill)
    (skill / "scratch").write_text("b")
    assert compute_tree_digest(skill) == digest
    (skill / "tracked").write_text("b")
    assert compute_tree_digest(skill) != digest


def test_no_symlink_escape(tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        compute_tree_digest(tmp_path)


def test_untracked_package_inside_checkout(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    package = tmp_path / "dist"
    package.mkdir()
    artifact = package / "profile"
    artifact.write_text("original")
    artifact.chmod(0o644)
    expected = sha(f"profile\t644\t{sha('original')}\n")
    assert compute_tree_digest(package) == expected
    assert compute_tree_digest(package, packaged=True) == expected
    artifact.write_text("updated")
    assert compute_tree_digest(package) != expected


def test_lineage_priority() -> None:
    args = dict(product_id="alpha", healing_task_id="H1", error_fingerprint="blocked mirror")
    assert compute_lineage_id(**args, repo_id="r", mr_iid="42") == (
        "lin_" + sha("mr|alpha|r|42")[:12]
    )
    assert compute_lineage_id(**args, repo_id="r") == "lin_" + sha("fp|alpha|blocked mirror")[:12]
    assert compute_lineage_id(product_id="alpha", healing_task_id="H1") == "lin_unk_H1"


@pytest.mark.parametrize("prefix", ["pat", "vocab", "shared"])
def test_anchor_prefix_is_never_a_product_repo(prefix: str) -> None:
    with pytest.raises(ValueError):
        validate_repo_id(prefix)


def test_qualified_node_refs() -> None:
    assert parse_node_ref("vocab:tech:maven:3.8+") == ("vocab", "tech:maven:3.8+")
    for prefix in ("shared", "bwd-kb-shared", "bwd-kb-alpha"):
        assert parse_node_ref(prefix + ":CASE-0001") == (prefix, "CASE-0001")
    assert parse_node_ref("pat:PAT-001") == ("pat", "PAT-001")


@pytest.mark.parametrize("ref", ["", "CASE-01", ":id", "shared:", " :id"])
def test_invalid_node_ref(ref: str) -> None:
    with pytest.raises(ValueError):
        parse_node_ref(ref)


@pytest.mark.parametrize("scope", ["internal-public", "product:alpha", "project:beta/shop-2"])
def test_valid_scope(scope: str) -> None:
    assert validate_access_scope(scope) == scope


@pytest.mark.parametrize(
    "scope",
    [
        None,
        "",
        "public",
        "product:",
        "product:a/b",
        "project:a",
        "project:/b",
        "project:a/",
        "project:a/b/c",
        "project:a/b:c",
        "product:*",
        "product:a\n",
    ],
)
def test_scope_fails_closed(scope: str | None) -> None:
    with pytest.raises(ValueError):
        validate_access_scope(scope)

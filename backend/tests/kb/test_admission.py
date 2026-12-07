import os
import subprocess

import pytest
import yaml

from bwd.domains.kb.facade import AdmissionError, validate_commits
from bwd.kernel.settings import ROOT

SHARED = "bwd-kb-shared"
ALPHA = "bwd-kb-alpha"


@pytest.mark.parametrize(
    "old,new",
    [
        ("access_scope: internal-public\n", ""),
        ("access_scope: internal-public", "access_scope: project:alpha"),
        ("category: build/dependency-resolution", "category: missing"),
        ("tech:maven:3.8+", "tech:missing"),
        ("ref: java-maven", "ref: missing"),
        ("level: stack_family", "level: project"),
        ("- KNW-0001", "- bwd-kb-alpha:KNW-0001"),
        ("- KNW-0001", "- KNW-MISSING"),
        ("- KNW-0001", "- PIT-0001"),
        ("pattern_id: PAT-DEMO-001", "pattern_id: unsupported"),
        ("type: case", "type: case\nedges: [{edge_type: DERIVED_FROM}]"),
        ("## 根因机制", "password: unredacted-demo-value"),
        ("## 根因机制", "Authorization: Bearer demo.test.credential"),
    ],
)
def test_07_commit_ci_rejects_invalid_frontmatter_or_plaintext(repos, old, new):
    path = repos.file(SHARED, "CASE-0001")
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new))
    repos.commit(SHARED)
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, repos.heads)


def run_kb_ci(repos, repo, commit):
    return subprocess.run(
        ["make", "kb-ci", f"KB_COMMITS={repo}={commit}"],
        cwd=ROOT,
        env={**os.environ, "BWD_DEMO_GIT_DIR": str(repos.root), "BWD_KB_GIT_ADAPTER": "local_bare"},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    "repo,prefix,body",
    [
        (ALPHA, "glpat-", "日志中出现{}。"),
        (SHARED, "gldt-", "构建输出为 `{}`。"),
        (ALPHA, "glrt-", "```text\n{}\n```"),
        (SHARED, "glptt-", "触发请求 ({})。"),
        (ALPHA, "glcbt-", "{}"),
    ],
    ids=["personal-access", "deploy", "runner", "pipeline-trigger", "ci-job"],
)
def test_07_kb_ci_rejects_bare_gitlab_token_in_markdown_body(repos, repo, prefix, body):
    token = prefix + "Ab12_cdE-34Fg56hIJ78"
    path = repos.file(repo, "CASE-0001")
    path.write_text(path.read_text() + "\n" + body.format(token) + "\n")
    result = run_kb_ci(repos, repo, repos.commit(repo))

    assert result.returncode != 0
    assert f"KB CI rejected: {path.relative_to(repos.root)}: Plaintext credential" in result.stderr
    assert token not in result.stdout + result.stderr


def test_07_kb_ci_allows_gitlab_prefix_and_placeholders_at_clean_pin(repos):
    path = repos.file(ALPHA, "CASE-0001")
    example = "前缀为 `glpat-`，示例使用 `glpat-<redacted>` 或 `${GITLAB_TOKEN}`。"
    path.write_text(path.read_text() + f"\n{example}\n")
    clean_commit = repos.commit(ALPHA)
    path.write_text(path.read_text() + "\n" + "glpat-" + "0" * 20 + "\n")
    repos.commit(ALPHA)

    result = run_kb_ci(repos, ALPHA, clean_commit)
    assert result.returncode == 0, result.stderr
    assert f"{ALPHA} {clean_commit}" in result.stdout
    assert "KB CI passed" in result.stdout


@pytest.mark.parametrize("bad", ["DERIVED_FROM", "OPEN_EDGE", "INSTANCE_OF", "GUIDED_BY"])
def test_07_cross_links_accept_only_declared_matrix(repos, bad):
    repos.links(ALPHA, [{"src_ref": "CASE-0001", "dst_ref": "CASE-0002", "edge_type": bad}])
    repos.commit(ALPHA)
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, repos.heads)


@pytest.mark.parametrize(
    "src,dst",
    [
        ("PIT-0001", "CASE-0002"),
        ("CASE-0001", "PIT-0001"),
        ("bwd-kb-beta:CASE-0001", "shared:CASE-0001"),
        ("CASE-0001", "bwd-kb-beta:CASE-0001"),
    ],
)
def test_07_both_cross_link_endpoints_follow_matrix_and_direction(repos, src, dst):
    repos.links(ALPHA, [{"src_ref": src, "dst_ref": dst, "edge_type": "CONFLICTS_WITH"}])
    repos.commit(ALPHA)
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, repos.heads)


@pytest.mark.parametrize(
    "repo,src,dst,kind",
    [
        (SHARED, "CASE-0001", f"{ALPHA}:CASE-0002", "CONFLICTS_WITH"),
        (ALPHA, "shared:CASE-0001", "CASE-0002", "CONFLICTS_WITH"),
        (ALPHA, f"{SHARED}:CASE-0001", f"{ALPHA}:CASE-0002", "SUPERSEDES"),
    ],
)
def test_07_shared_to_product_direction_is_rejected_in_each_declaring_repo(
    repos, repo, src, dst, kind
):
    repos.links(repo, [{"src_ref": src, "dst_ref": dst, "edge_type": kind}])
    repos.commit(repo)
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, repos.heads)


def test_07_product_declaration_preserves_allowed_directions(repos):
    pairs = [
        ("CASE-0001", f"{ALPHA}:CASE-0002"),
        ("CASE-0001", "shared:CASE-0002"),
        ("shared:CASE-0001", f"{SHARED}:CASE-0002"),
    ]
    repos.links(
        ALPHA, [{"src_ref": src, "dst_ref": dst, "edge_type": "SUPERSEDES"} for src, dst in pairs]
    )
    repos.commit(ALPHA)
    corpus = validate_commits(repos.host, repos.heads)
    links = corpus.members[ALPHA, "relations/cross_links.yaml"]
    assert [(e.edge.src_ref, e.edge.dst_ref) for e in corpus.edges[links.file.blob_sha]] == pairs


@pytest.mark.parametrize("prefix", ["pat", "vocab", "shared"])
def test_07_reserved_repository_alias_rejected_before_git(repos, prefix):
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, {**repos.heads, prefix: repos.heads[ALPHA]})


def test_07_product_admission_uses_exact_supplied_shared_commit(repos):
    old_shared = repos.heads[SHARED]
    path = repos.root / SHARED / "_meta/tech_entities.yaml"
    path.write_text(path.read_text() + "- id: tech:fixture:v2\n  name: 新工具链\n")
    repos.commit(SHARED)
    repos.change(ALPHA, "CASE-0001", tech_entities=[{"id": "tech:fixture:v2"}])
    repos.commit(ALPHA)
    with pytest.raises(AdmissionError):
        validate_commits(repos.host, {**repos.heads, SHARED: old_shared})
    assert "tech:fixture:v2" in validate_commits(repos.host, repos.heads).vocab


def test_07_cross_links_also_requires_explicit_access_scope(repos):
    path = repos.root / ALPHA / "relations/cross_links.yaml"
    row = yaml.safe_load(path.read_text())
    del row["access_scope"]
    path.write_text(yaml.safe_dump(row))
    repos.commit(ALPHA)
    with pytest.raises(AdmissionError, match="access_scope"):
        validate_commits(repos.host, repos.heads)

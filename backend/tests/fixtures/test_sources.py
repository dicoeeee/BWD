import json
import subprocess

import yaml

from bwd.kernel.digests import compute_lineage_id, validate_access_scope
from bwd.kernel.enums import KbDocType, KbItemStatus, KbScopeLevel
from bwd.kernel.settings import ROOT

FIXTURES = ROOT / "fixtures"


def test_plain_sources_and_no_gitlinks() -> None:
    assert FIXTURES.is_dir()
    assert not any(p.is_symlink() or p.name == ".git" for p in FIXTURES.rglob("*"))
    index = subprocess.check_output(["git", "ls-files", "--stage", "fixtures"], cwd=ROOT)
    assert not any(row.startswith(b"160000") for row in index.splitlines())


def test_kb_examples_have_real_targets_and_private_cases() -> None:
    repos = FIXTURES / "kb_repos"
    meta = repos / "bwd-kb-shared/_meta"

    def vocab(name):
        return {entry["id"] for entry in yaml.safe_load((meta / f"{name}.yaml").read_text())}

    categories, entities, scopes = map(vocab, ["categories", "tech_entities", "scopes"])
    docs = {}
    for repo in ("shared", "alpha", "beta"):
        base = repos / f"bwd-kb-{repo}"
        for path in base.rglob("*.md"):
            _, frontmatter, body = path.read_text().split("---", 2)
            fm = yaml.safe_load(frontmatter)
            assert fm["id"] == path.stem and (repo, path.stem) not in docs
            docs[repo, path.stem] = fm
            assert fm["type"] in KbDocType and fm["status"] in KbItemStatus
            assert fm["category"] in categories and fm["scope"]["level"] in KbScopeLevel
            assert fm["scope"]["ref"] in scopes
            assert {tech["id"] for tech in fm["tech_entities"]} <= entities
            assert isinstance(fm["ai_access"], bool) and validate_access_scope(fm["access_scope"])
            assert len(body.split("## ")) >= (6 if fm["type"] == "case" else 4)
        links = yaml.safe_load((base / "relations/cross_links.yaml").read_text())
        assert validate_access_scope(links["access_scope"])
        for edge in links["edges"]:
            assert edge["edge_type"] in {"SUPERSEDES", "CONFLICTS_WITH"}
            for field in ("src_ref", "dst_ref"):
                assert docs[repo, edge[field]]["type"] in {"case", "knowledge"}
    assert 40 <= len(docs) <= 50
    assert len({d["title"] for (r, k), d in docs.items() if k == "CASE-0001"}) == 3
    assert any(d["access_scope"].startswith("project:") for d in docs.values())
    assert any(not d["ai_access"] for d in docs.values())
    samples = FIXTURES / "ba_and_mr_samples"
    patterns = {p["pattern_id"] for p in json.loads((samples / "patterns.json").read_text())}
    assert {d["pattern_id"] for d in docs.values() if "pattern_id" in d} == patterns
    for product, repo in (("alpha", "alpha"), ("beta", "beta"), ("gamma", "shared")):
        task = json.loads((samples / product / "ba.json").read_text())["task"]
        assert docs[repo, "CASE-0001"]["source_lineage_id"] == compute_lineage_id(
            product, task["healing_task_id"], task["repo_id"], task["mr_iid"]
        )
    for (repo, _), doc in docs.items():
        for field, kind in (("pitfalls", "pitfall"), ("related_playbooks", "knowledge")):
            for target in doc.get(field, []):
                ns, sep, node = target.partition(":")
                assert not sep or ns == "shared"
                assert docs[ns if sep else repo, node if sep else target]["type"] == kind


def test_three_products_have_separate_ba_and_mr_evidence() -> None:
    for product in ("alpha", "beta", "gamma"):
        base = FIXTURES / "ba_and_mr_samples" / product
        ba = json.loads((base / "ba.json").read_text())
        mr = json.loads((base / "mr.json").read_text())
        assert ba["task"]["product_id"] == product
        assert ba["task"]["mr_ref"] == mr["mr_ref"]
        report = (base / "analysis-fix.md").read_text()
        assert all(f"## {n}. " in report for n in range(1, 7))
        assert ba["rounds"][0]["invocation_id"] in report
        assert (base / "wiki.md").stat().st_size > 0
        diff = (base / mr["human_net_diff_uri"]).read_text()
        assert diff.startswith("diff --git ")
        assert "human_net_diff_uri" not in ba["task"]

"""Git and Wiki history for the disposable web database only."""

from sqlalchemy.orm import Session

from bwd.adapters.mock.corp_wiki import CorpWikiMock
from bwd.apps.bootstrap import build_auth, build_kb, build_migrations
from bwd.domains.kb.facade import BatchRequest, Decision
from bwd.kernel.models import ProblemPattern

ALPHA = "bwd-kb-alpha"
SHARED = "bwd-kb-shared"


def add_kb_samples(engine, settings):
    if not engine.url.database.startswith("bwd_web_") or not settings.storage_bucket.startswith("bwd-web-"):
        raise ValueError("Expected disposable web resources")
    kb = build_kb(settings, engine=engine)
    git = kb.git
    pins = {}
    for repo, path, before, after in [
        (SHARED, "_meta/tech_entities.yaml", "name: Java 17", "name: OpenJDK 17"),
        (ALPHA, "pitfalls/PIT-0002.md", "status: published", "status: deprecated"),
        (ALPHA, "cases/build/toolchain/CASE-0002.md", "status: published", "status: draft"),
        (ALPHA, "cases/build/toolchain/CASE-0001.md", "- PIT-0001", "- PIT-0001\n- PIT-0002"),
        (ALPHA, "relations/cross_links.yaml", "edges:", """edges:
- src_ref: CASE-0001
  edge_type: CONFLICTS_WITH
  dst_ref: shared:CASE-0001
  properties: {reason: 私仓镜像与工具链故障需分别验证}
- src_ref: CASE-0001
  edge_type: SUPERSEDES
  dst_ref: shared:CASE-0001
  properties: {reason: 兼容模块优先按产品约束排查}"""),
    ]:
        head = pins.get(repo) or git.resolve_commit(repo, "refs/heads/main")
        old = git.read_tree(repo, head)[path]
        assert before in old.content.decode()
        pins[repo] = git.commit_candidate_edit(
            repo, "candidate/kb", path, old.content.decode().replace(before, after),
            old.blob_sha, "Web verification", expected_base_commit=head
        ).commit_sha
    snap = kb.build(pins)
    beta_repo = "bwd-kb-beta"
    links = "relations/cross_links.yaml"
    base = git.read_tree(beta_repo, snap.repo_commits[beta_repo].commit_sha)[links]
    extra = git.commit_candidate_edit(
        beta_repo, "candidate/preview", links,
        base.content.decode() + "\n- {src_ref: CASE-0001, edge_type: CONFLICTS_WITH, dst_ref: 'shared:CASE-0001'}\n",
        base.blob_sha, "Declare a second product conflict"
    )
    preview = kb.build({**pins, beta_repo: extra.commit_sha})
    with Session(engine) as db, db.begin():
        alias = db.get_one(ProblemPattern, "PAT-DEMO-002")
        root = db.get_one(ProblemPattern, "PAT-DEMO-004")
        assert root.skill_id == alias.skill_id
        alias.merged_into_pattern_id = root.pattern_id
        root.occurrences_4w = 12

    who = build_auth(settings).resolve_caller({"x-bwd-user": "reviewer"})
    wiki = build_migrations(settings, kb)

    def populate(product, count=1):
        batch = wiki.create(who, BatchRequest(product=product, sample_size=count))
        wiki.populate(batch.batch_id)
        return wiki.list_rows(who, batch.batch_id)

    def approve(row):
        return wiki.decide(who, row.migration_id, Decision(decision="approve", expected_blob_sha=row.expected_blob_sha))

    row = approve(populate("alpha")[0])
    git.commit_candidate_edit(
        ALPHA, "candidate/wiki", row.target_file_path,
        row.draft_markdown + "\n\n## 人工补充的验证步骤\n\n在 JDK 11 下执行 mvn verify，检查字节码版本为 55。\n",
        row.last_applied_blob_sha, "Clarify verification for Java 11"
    )
    conflict = populate("alpha")[0]
    assert conflict.review_status == "conflict"
    for page in ("构建缓存清理", "锁文件校验", "工具链版本检查"):
        wiki.wiki.publish("beta", page, "r2", f"# {page}\n\n运行 pnpm install 并检查退出码。",
                          "https://wiki.example.invalid/beta")
    beta = populate("beta", 2)
    approve(next(r for r in beta if r.sampled))
    # Separate re-import with non-null frozen SHAs. Only this batch will race a peer writer.
    wiki.wiki = CorpWikiMock(settings.demo_git_dir / "empty-wiki")
    for revision in ("r1", "r2"):
        for key in ("版本检查", "依赖核验"):
            wiki.wiki.publish("alpha", key, revision, f"# {key} {revision}\n\n执行 mvn verify。",
                              "https://wiki.example.invalid/alpha")
        rows = populate("alpha")
        approve(next(r for r in rows if r.sampled))
        retry = next(r for r in rows if not r.sampled)
        if revision == "r1":
            approve(retry)
    assert retry.expected_blob_sha and retry.review_status == "pending"
    return {"KB_TEST_COLD": row.batch_id, "KB_TEST_WIKI_PIN": row.last_applied_commit,
            "KB_TEST_RETRY": retry.migration_id, "KB_TEST_RETRY_BATCH": retry.batch_id,
            "KB_TEST_PREVIEW": preview.snapshot_id, "KB_TEST_SNAPSHOT": snap.snapshot_id, "KB_TEST_WIKI": conflict.batch_id,
            "KB_TEST_BULK": beta[0].batch_id}

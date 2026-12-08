import shutil

import httpx
import pytest
import yaml

from bwd.adapters.git import git
from bwd.adapters.mock.kb_git import LocalBareGit
from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.domains.kb.facade import KnowledgeBase
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.settings import ROOT, Settings

SHARED, ALPHA, BETA = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")


class Repos:
    def __init__(self, root, heads):
        self.root = root
        self.host = LocalBareGit(root)
        self.heads = heads.copy()

    @classmethod
    def build(cls, root):
        heads = {}
        for repo in (SHARED, ALPHA, BETA):
            tree = root / repo
            shutil.copytree(ROOT / "fixtures/kb_repos" / repo, tree)
            git(tree, "init", "-q", "--template=", "-b", "main")
            git(tree, "add", ".")
            git(tree, "commit", "-qm", "fixture")
            heads[repo] = git(tree, "rev-parse", "HEAD").strip()
            bare = root / f"{repo}.git"
            # A path push leaves both repositories standalone (no origin, alternates or gitfile).
            git(root, "init", "-q", "--template=", "--bare", "-b", "main", str(bare))
            git(tree, "push", "--quiet", str(bare), "main")
        return cls(root, heads)

    def copy_to(self, root):
        shutil.copytree(self.root, root)
        return Repos(root, self.heads)

    def file(self, repo, node):
        return next((self.root / repo).rglob(f"{node}.md"))

    def change(self, repo, node, **fields):
        path = self.file(repo, node)
        _, front, body = path.read_text().split("---", 2)
        meta = yaml.safe_load(front)
        meta.update(fields)
        path.write_text("---\n" + yaml.safe_dump(meta, allow_unicode=True) + "---" + body)
        return path

    def links(self, repo, edges, **flags):
        path = self.root / repo / "relations/cross_links.yaml"
        meta = yaml.safe_load(path.read_text())
        meta.update(edges=edges, **flags)
        path.write_text(yaml.safe_dump(meta))

    def commit(self, repo):
        tree = self.root / repo
        git(tree, "add", "-A")
        git(tree, "commit", "-qm", "change")
        git(tree, "push", "--quiet", str(self.root / f"{repo}.git"), "main")
        self.heads[repo] = git(tree, "rev-parse", "HEAD").strip()
        return self.heads[repo]


@pytest.fixture
def repos(tmp_path, kb_repo_template):
    return kb_repo_template.copy_to(tmp_path / "repos")


@pytest.fixture
def kb(engine, repos):
    return KnowledgeBase(engine, repos.host, (SHARED, ALPHA, BETA))


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(kb, monkeypatch, storage):
    monkeypatch.setattr(bootstrap, "build_storage", lambda settings: storage)
    monkeypatch.setattr(bootstrap, "build_kb", lambda settings: kb)
    transport = httpx.ASGITransport(app=create_app(Settings()))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers={"x-bwd-user": "alpha"}
    ) as http:
        yield http


@pytest.fixture
def caller():
    return TrustedCallerIdentity(
        user_id="alpha", allowed_products={"alpha"}, allowed_projects={"core"}
    )

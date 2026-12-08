import stat

from kb_fixtures import ALPHA, BETA, SHARED

from bwd.adapters.git import git


def files(root):
    result = {}
    for path in root.rglob("*"):
        assert not path.is_symlink(), path
        if path.is_file():
            result[path.relative_to(root)] = (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
    return result


def test_git_copies_have_private_objects_refs_modes_and_worktrees(
    kb_repo_template, tmp_path, monkeypatch
):
    template = kb_repo_template
    a, b = (template.copy_to(tmp_path / name) for name in ("a", "b"))
    original = files(template.root)
    assert files(a.root) == files(b.root) == original
    for path in original:
        assert len({(repo.root / path).stat().st_ino for repo in (a, b, template)}) == 3, path
    for repo in (a, b, template):
        assert repo.host.directory == repo.root.resolve()
        for name in (SHARED, ALPHA, BETA):
            tree, bare = repo.root / name, repo.root / f"{name}.git"
            assert (tree / ".git").is_dir()
            for path, git_dir in ((tree, tree / ".git"), (bare, bare)):
                assert not git(path, "remote").strip()
                assert not (git_dir / "objects/info/alternates").exists()
                assert not (git_dir / "gitdir").exists()
                resolved = git(path, "rev-parse", "--absolute-git-dir").strip()
                assert resolved == str(git_dir.resolve())

    path = a.file(ALPHA, "CASE-0001")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated.git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "unrelated.index"))
    path.chmod(path.stat().st_mode ^ stat.S_IXUSR)
    path.write_text(path.read_text() + "\ncopy A\n")
    new = a.commit(ALPHA)
    assert a.host.resolve_commit(ALPHA, "main") == new != b.heads[ALPHA]
    assert b.heads == template.heads and a.heads != template.heads
    for repo in (b, template):
        assert repo.host.resolve_commit(ALPHA, "main") == repo.heads[ALPHA]
        assert files(repo.root) == original

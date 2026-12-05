import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bwd.apps.bootstrap import build_ports
from bwd.kernel.settings import Settings

SCHEMA = {
    "type": "object",
    "required": ["result"],
    "properties": {"result": {"type": "string", "enum": ["ok"]}},
    "additionalProperties": False,
}


@pytest.fixture
def repo(tmp_path):
    tree = tmp_path / "repo"
    tree.mkdir()
    (tree / "doc.md").write_text("old\n")
    (tree / "other.md").write_text("keep\n")
    (tree / ".gitignore").write_text("ignored\n")
    git = ["git", "-C", tree, "-c", "user.name=test", "-c", "user.email=test@localhost"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "--no-gpg-sign", "-qm", "base"], check=True)
    return tree


@pytest.fixture(params=["ordinary", "kb-linked"])
def source(request, tmp_path, repo, ports):
    if request.param == "ordinary":
        return repo, repo / ".git"
    bare = tmp_path / "kb.git"
    subprocess.run(["git", "clone", "--bare", repo, bare], check=True, capture_output=True)
    tree = ports.kb_git.checkout_clean_worktree("kb", "HEAD")
    assert (tree / ".git").is_file()
    return tree, bare


@pytest.fixture
def fake(tmp_path):
    def build(script):
        path = tmp_path / "fake-icode"
        path.write_text(
            f"#!{sys.executable}\n"
            + """
import json, os, subprocess, sys, time
from pathlib import Path
assert sys.argv[1:5] == ["run", "--agent", "my-agent", "--workdir"]
assert Path(sys.argv[5]) == Path.cwd() and sys.argv[6] == "--json"
task = json.loads(Path(sys.argv[sys.argv.index("--task")+1]).read_text())
def reply(obj):
    print(json.dumps({"session_id":"test","duration":0.1,"result":json.dumps(obj)}))
"""
            + script
        )
        path.chmod(0o755)
        return build_ports(
            Settings(agent_runtime_adapter="icode", icode_bin=str(path), icode_agent="my-agent")
        ).agent_runtime

    return build


@pytest.mark.parametrize("kind", ["attribution", "pattern_match", "wiki_convert"])
def test_stub_and_icode_structured_schema(ports, fake, tmp_path, kind):
    context = tmp_path / "input.md"
    context.write_text("example")
    cli = fake("""
assert task["prompt"] == "inspect"
assert Path(task["context_files"][0]).read_text() == "example"
reply({"result":"ok"})
""")
    for agent in [ports.agent_runtime, cli]:
        assert agent.run_structured_task(kind, "inspect", [context], SCHEMA) == {"result": "ok"}


def test_git_diff_from_real_changes_including_untracked(ports, fake, repo):
    cli = fake("""
Path("doc.md").write_text("fixed")
Path("new.md").write_text("new")
reply({"modified_files": ["doc.md","new.md"]})
""")
    result = cli.generate_git_diff(repo, "repair", ["doc.md", "new.md"])
    assert set(result.modified_files) == {"doc.md", "new.md"}
    assert "+fixed" in result.diff_text and "new file" in result.diff_text
    subprocess.run(
        ["git", "-C", repo, "apply", "--check", "-"], input=result.diff_text, text=True, check=True
    )
    stub = ports.agent_runtime
    diff = stub.generate_git_diff(repo, "repair", ["doc.md"])
    assert diff == stub.generate_git_diff(repo, "repair", ["doc.md"])
    assert diff.modified_files == ("doc.md",) and "+repair" in diff.diff_text
    assert (repo / "doc.md").read_text() == "old\n"


def test_disposable_git_metadata_hides_source(fake, source):
    tree, common = source
    agent = fake(f"""
metadata = Path(".git")
assert not (metadata / "FETCH_HEAD").exists()
assert not (metadata / "logs").exists()
for file in metadata.rglob("*"):
    if file.is_file():
        data = file.read_bytes()
        assert {os.fsencode(tree.resolve())!r} not in data
        assert {os.fsencode(common.resolve())!r} not in data
assert Path({str(tree / "other.md")!r}).stat().st_mode == {(tree / "other.md").stat().st_mode}
Path("doc.md").write_text("fixed")
reply({{"modified_files": ["doc.md"]}})
""")
    assert "+fixed" in agent.generate_git_diff(tree, "repair", ["doc.md"]).diff_text
    assert (tree / "doc.md").read_text() == "old\n"
    assert (tree / "other.md").read_text() == "keep\n"


@pytest.mark.parametrize(
    "attack",
    [
        '(source / "other.md").write_text("bad")',
        '(source / "new.md").touch()',
        '(source / "notes.txt").write_text("new")',
        'subprocess.run(["git", "-C", source, "symbolic-ref", "HEAD", "refs/heads/other"], '
        "check=True)",
        'subprocess.run(["git", "-C", source, "update-ref", "refs/heads/injected", "HEAD"], '
        "check=True)",
    ],
    ids=["tracked", "new-untracked", "existing-untracked", "private-head", "shared-ref"],
)
def test_direct_source_changes_invalidate_patch(fake, source, attack):
    tree, _ = source
    (tree / "notes.txt").write_text("old")
    agent = fake(f"""
source = Path({str(tree)!r})
{attack}
Path("doc.md").write_text("fixed")
reply({{"modified_files": ["doc.md"]}})
""")
    with pytest.raises(ValueError, match="source"):
        agent.generate_git_diff(tree, "repair", ["doc.md"])


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        "[]",
        '{"result":"ok"} trailing',
        '{"result":"bad"}',
        '{"result":"ok","other":"no"}',
        '{"result":NaN}',
        '{"result":"bad","result":"ok"}',
        '{"session_id":"id","result":"not JSON","duration":1}',
    ],
)
def test_bad_json_or_schema(fake, output):
    agent = fake(f"print({output!r})")
    with pytest.raises(ValueError):
        agent.run_structured_task("attribution", "inspect", [], SCHEMA)


@pytest.mark.parametrize(
    "change",
    [
        'Path("extra").touch()',
        'Path("ignored").touch()',
        'Path(".git/unauthorized").touch()',
        'Path("../outside").touch()',
        'Path(".gitignore").chmod(0o600)',
        'Path("extra").touch()\nsubprocess.run(["git","add","extra"], check=True)\n'
        'Path("extra").unlink()',
        'Path("doc.md").unlink(); Path("doc.md").symlink_to("/etc/passwd")',
        'subprocess.run(["git","-c","user.name=x","-c","user.email=x@localhost",'
        '"commit","--no-gpg-sign","--allow-empty","-qm","tampered"], check=True)',
        'Path("doc.md").write_text("unreported")',
    ],
)
def test_disallowed_or_unreported_change(fake, repo, change):
    agent = fake(change + '\nreply({"modified_files":[]})')
    with pytest.raises(ValueError):
        agent.generate_git_diff(repo, "repair", ["doc.md"])
    assert (repo / "doc.md").read_text() == "old\n"
    assert not (repo / "extra").exists()


@pytest.mark.parametrize("path", ["../x", "/tmp/x", ".git/config", "a/../b", "C:\\x"])
def test_invalid_allowlist_rejected_before_spawn(fake, repo, path):
    agent = fake('raise RuntimeError("must not spawn")')
    with pytest.raises(ValueError):
        agent.generate_git_diff(repo, "repair", [path])


def test_timeout_kills_child_process_group(fake, repo, tmp_path):
    pidfile = tmp_path / "pids"
    agent = fake(f"""
child = subprocess.Popen([sys.executable, "-c",
 "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(20)"])
Path({str(pidfile)!r}).write_text(json.dumps([os.getpid(), child.pid]))
time.sleep(20)
""")
    with pytest.raises(TimeoutError):
        agent.generate_git_diff(repo, "repair", ["doc.md"], timeout_sec=1)
    for pid in json.loads(pidfile.read_text()):
        # An orphaned zombie has exited and can await reaping by the CI init process.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            stat = Path(f"/proc/{pid}/stat")
            if stat.exists() and ") Z " in stat.read_text():
                break
            time.sleep(0.02)
        else:
            pytest.fail(f"process {pid} survived timeout")


def test_cli_error_is_sanitized(fake):
    with pytest.raises(RuntimeError) as exc:
        fake('sys.exit("secret")').run_structured_task("attribution", "inspect", [], SCHEMA)
    assert "secret" not in str(exc.value)


def test_staged_allowed_edit_and_false_declaration(fake, repo):
    agent = fake("""
Path("doc.md").write_text("ok")
subprocess.run(["git","add","doc.md"],check=True)
reply({"modified_files":["doc.md"]})
""")
    assert "+ok" in agent.generate_git_diff(repo, "repair", ["doc.md"]).diff_text
    agent = fake('reply({"modified_files":["../escape"]})')
    with pytest.raises(ValueError):
        agent.generate_git_diff(repo, "repair", ["doc.md"])


@pytest.mark.skipif(not Settings().run_live_icode_smoke, reason="BWD_RUN_LIVE_ICODE_SMOKE=1")
def test_live_icode_zero_business_data():
    cli = build_ports(Settings(agent_runtime_adapter="icode")).agent_runtime
    assert cli.run_structured_task("wiki_convert", 'Return only {"result":"ok"}', [], SCHEMA) == {
        "result": "ok"
    }

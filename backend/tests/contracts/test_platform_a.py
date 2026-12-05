import tarfile
import zipfile

import pytest

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, PlatformATerminalError, PlatformATimeoutError

SKILL = "ci-self-healing"


def test_zip_and_tree_share_digest_across_skills(ports, package, tmp_path):
    _, digest = package
    archive = tmp_path / "package.zip"
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.write(tmp_path / "bundle/profile", "profile")
        zip_file.writestr(".DS_Store", b"ignore")
    api = ports.platform_a
    old = api.get_active_version("other")
    assert api.upload_and_activate(SKILL, "v2", archive, digest, "key").active_version == "v2"
    assert api.get_active_version("other") == old


@pytest.fixture
def package(tmp_path):
    tree = tmp_path / "bundle"
    tree.mkdir()
    (tree / "profile").write_text("enterprise")
    (tree / "profile").chmod(0o755)
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tree, arcname=".")
    return archive, compute_tree_digest(tree, packaged=True)


def test_normal_activate_replay_and_conditional_rollback(ports, package):
    api = ports.platform_a
    old = api.get_active_version(SKILL)
    receipt = api.upload_and_activate(SKILL, "v2", *package, "key")
    assert receipt.active_version == "v2"
    assert api.get_active_version(SKILL).active_enterprise_bundle_sha256 == package[1]
    with pytest.raises(ConflictError):
        api.upload_and_activate(SKILL, "v3", *package, "key")
    with pytest.raises(ConflictError):
        api.rollback_to_version(SKILL, old.active_version, "wrong")
    api.rollback_to_version(SKILL, old.active_version, "v2")
    assert api.upload_and_activate(SKILL, "v2", *package, "key") == receipt
    assert api.get_active_version(SKILL) == old


@pytest.mark.parametrize("operation", ["activate", "rollback"])
@pytest.mark.parametrize(
    "mode",
    [
        "explicit_terminal_failure",
        "timeout_but_activated",
        "timeout_and_old_not_in_flight",
        "timeout_and_in_flight_old",
        "timeout_and_digest_mismatch",
        "timeout_and_query_fails",
        "timeout_and_third_version",
    ],
)
def test_anti_04_query_after_fault(ports, package, mode, operation, set_fault):
    api = ports.platform_a
    initial = api.get_active_version(SKILL)
    target, digest = "v2", package[1]
    if operation == "rollback":
        api.upload_and_activate(SKILL, "v2", *package, "key")
        target, digest = initial.active_version, initial.active_enterprise_bundle_sha256
    old = api.get_active_version(SKILL)
    set_fault(api, mode)
    terminal = mode == "explicit_terminal_failure"
    with pytest.raises(PlatformATerminalError if terminal else PlatformATimeoutError):
        if operation == "rollback":
            api.rollback_to_version(SKILL, target, old.active_version)
        else:
            api.upload_and_activate(SKILL, target, *package, "key")
    if mode == "timeout_and_query_fails":
        with pytest.raises(PlatformATimeoutError):
            api.get_active_version(SKILL)
        return
    state = api.get_active_version(SKILL)
    if terminal or mode == "timeout_and_old_not_in_flight":
        assert state == old and not state.in_flight
    elif mode == "timeout_and_in_flight_old":
        assert state == old.model_copy(update={"in_flight": True})
    elif mode == "timeout_and_third_version":
        assert state.active_version not in (target, old.active_version)
    else:
        assert state.active_version == target and not state.in_flight
        assert (state.active_enterprise_bundle_sha256 == digest) == (
            mode == "timeout_but_activated"
        )


def test_bad_digest_or_unsafe_archive_cannot_activate(ports, package, tmp_path):
    api = ports.platform_a
    old = api.get_active_version(SKILL)
    with pytest.raises(PlatformATerminalError):
        api.upload_and_activate(SKILL, "v2", package[0], "0" * 64, "key")
    bad = tmp_path / "bad.tar"
    with tarfile.open(bad, "w") as tar:
        tar.addfile(tarfile.TarInfo("../escape"))
    with pytest.raises(PlatformATerminalError):
        api.upload_and_activate(SKILL, "v2", bad, package[1], "bad")
    assert api.get_active_version(SKILL) == old

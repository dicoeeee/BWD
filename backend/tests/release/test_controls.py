import subprocess
import sys

from fastapi.testclient import TestClient
from release_support import DEV, REVIEW, checked, fault

from bwd.apps.api.main import create_app
from bwd.apps.bootstrap import build_ports
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import Settings


def test_state_file(tmp_path, monkeypatch):
    state = tmp_path / "platform.json"
    monkeypatch.setenv("BWD_PLATFORM_A_STATE_FILE", str(state))
    with TestClient(create_app(), headers=REVIEW) as client:
        assert client.get("/readyz").json()["mock_faults_enabled"]
        fault(client, "timeout_but_activated")
        assert (
            checked(client.post(DEV, json={"eval_fast_demo_mode": True}))["platform_a_mode"]
            == "timeout_but_activated"
        )
        src = """
from bwd.apps.bootstrap import build_ports
from bwd.kernel.settings import Settings
from bwd.kernel.errors import PlatformATimeoutError
from bwd.kernel.digests import compute_tree_digest
s=Settings()
p=build_ports(s).platform_a
path=s.fixtures_dir/'mini_skill_repo'
try:
    p.upload_and_activate('cross','v2',path,compute_tree_digest(path,packaged=True),'once')
except PlatformATimeoutError:
    pass
else: raise AssertionError()
"""
        subprocess.run([sys.executable, "-c", src], check=True)
        assert state.is_file()
        p = build_ports(Settings()).platform_a
        old = p.get_active_version("cross")
        assert old.active_version == "v2"
        fault(client, "normal")
        path = Settings().fixtures_dir / "mini_skill_repo"
        assert old.active_enterprise_bundle_sha256 == compute_tree_digest(path, packaged=True)
        assert p.rollback_to_version("cross", "demo-1", "v2").active_version == "demo-1"
        assert (
            build_ports(Settings()).platform_a.get_active_version("cross").active_version
            == "demo-1"
        )
    with TestClient(
        create_app(
            Settings(
                adapter_mode="enterprise", eval_service_adapter="mock", platform_a_adapter="mock"
            )
        )
    ) as client:
        assert client.get("/readyz").json()["mock_faults_enabled"] is False
        assert client.get(DEV).status_code == client.post(DEV, json={}).status_code == 404

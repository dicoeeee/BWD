import pytest
from pydantic import ValidationError

from bwd.kernel.settings import Settings


def test_mock_defaults() -> None:
    assert Settings(_env_file=None).adapter_modes == {
        "ba": "mock",
        "code_host": "mock",
        "platform_a": "mock",
        "eval_service": "mock",
        "corp_wiki": "mock",
        "agent_runtime": "stub",
        "skill_harness": "mini_fixture",
        "storage": "minio",
        "kb_git": "local_bare",
        "auth": "mock_header",
    }


def test_enterprise_defaults_and_empty_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BWD_ADAPTER_MODE", "enterprise")
    monkeypatch.setenv("BWD_STORAGE_ADAPTER", "")
    assert Settings(_env_file=None).adapter_modes == {
        "ba": "enterprise",
        "code_host": "enterprise",
        "platform_a": "enterprise",
        "eval_service": "enterprise",
        "corp_wiki": "enterprise",
        "agent_runtime": "enterprise_acp",
        "skill_harness": "real_repo",
        "storage": "s3",
        "kb_git": "enterprise_git",
        "auth": "enterprise_sso",
    }


def test_per_adapter_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BWD_AGENT_RUNTIME_ADAPTER", "icode")
    monkeypatch.setenv("BWD_EVAL_SERVICE_ADAPTER", "internal")
    settings = Settings(_env_file=None)
    assert settings.adapter_modes["agent_runtime"] == "icode"
    assert settings.adapter_modes["eval_service"] == "internal"


def test_invalid_override_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BWD_STORAGE_ADAPTER", "internal")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

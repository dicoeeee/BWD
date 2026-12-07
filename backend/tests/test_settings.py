from pathlib import Path

import pytest
from pydantic import ValidationError

from bwd.kernel.settings import ROOT, Settings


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


@pytest.mark.parametrize("prefix", ["BWD_", "REVIEW_"])
def test_empty_process_override_masks_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"{prefix}ADAPTER_MODE=mock\n{prefix}AUTH_ADAPTER=mock_header\n")
    monkeypatch.setenv(prefix + "ADAPTER_MODE", "enterprise")
    monkeypatch.delenv(prefix + "AUTH_ADAPTER", raising=False)
    assert Settings(_env_file=dotenv, _env_prefix=prefix).adapter_modes["auth"] == "mock_header"
    monkeypatch.setenv(prefix + "AUTH_ADAPTER", "")
    assert Settings(_env_file=dotenv, _env_prefix=prefix).adapter_modes["auth"] == "enterprise_sso"
    assert (
        Settings(_env_file=dotenv, _env_prefix=prefix, auth_adapter="mock_header").adapter_modes[
            "auth"
        ]
        == "mock_header"
    )


def test_blank_dotenv_fields_keep_defaults() -> None:
    config = Settings(_env_file=ROOT / ".env.example")
    assert config.demo_git_dir == ROOT / ".local_runtime/kb_repos"
    assert config.kb_model_dir == ROOT / ".local_runtime/models"
    assert config.database_url is None
    assert config.kb_model_sha256 is None


def test_offline_model_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BWD_KB_MODEL_MODE", "local_onnx")
    assert Settings(_env_file=None).kb_model_mode == "local_onnx"
    monkeypatch.setenv("BWD_KB_MODEL_MODE", "local")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

import os
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote, unquote, urlsplit

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    InitSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ROOT = Path(__file__).resolve().parents[4]
AdapterMode = Literal["mock", "enterprise"]

# Values follow the mock / enterprise columns of docs/architecture.md §4.
ADAPTER_DEFAULTS = {
    "ba": ("mock", "enterprise"),
    "code_host": ("mock", "enterprise"),
    "platform_a": ("mock", "enterprise"),
    "eval_service": ("mock", "enterprise"),
    "corp_wiki": ("mock", "enterprise"),
    "agent_runtime": ("stub", "enterprise_acp"),
    "skill_harness": ("mini_fixture", "real_repo"),
    "storage": ("minio", "s3"),
    "kb_git": ("local_bare", "enterprise_git"),
    "auth": ("mock_header", "enterprise_sso"),
}


class EmptyAdapterEnvSettingsSource(InitSettingsSource):
    """Named source so process-empty adapter resets stay distinct in diagnostics."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BWD_",
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    adapter_mode: AdapterMode = "mock"
    ba_adapter: AdapterMode | None = None
    code_host_adapter: AdapterMode | None = None
    platform_a_adapter: AdapterMode | None = None
    eval_service_adapter: Literal["mock", "enterprise", "internal"] | None = None
    corp_wiki_adapter: AdapterMode | None = None
    agent_runtime_adapter: Literal["stub", "enterprise_acp", "icode"] | None = None
    skill_harness_adapter: Literal["mini_fixture", "real_repo"] | None = None
    storage_adapter: Literal["minio", "s3"] | None = None
    kb_git_adapter: Literal["local_bare", "enterprise_git"] | None = None
    auth_adapter: Literal["mock_header", "enterprise_sso"] | None = None

    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_database: str = "bwd"
    pg_user: str = "bwd"
    pg_password: SecretStr = SecretStr("bwd-local")
    database_url: SecretStr | None = None
    redis_port: int = 6379
    redis_url: SecretStr | None = None
    storage_port: int = 9000
    storage_endpoint: AnyHttpUrl | None = None
    storage_access_key: SecretStr = SecretStr("bwd-local")
    storage_secret_key: SecretStr = SecretStr("bwd-local-secret")
    storage_bucket: str = "bwd-artifacts"
    storage_region: str = "us-east-1"
    probe_timeout_seconds: int = Field(default=2, ge=2, le=30)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, gt=0, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    snapshot_id: str | None = None
    kb_model_mode: Literal["stub", "local_onnx"] = "stub"
    kb_model_dir: Path = ROOT / ".local_runtime/models"
    kb_model_sha256: str | None = None
    kb_reranker_sha256: str | None = None
    demo_git_dir: Path = ROOT / ".local_runtime/kb_repos"
    platform_a_state_file: Path | None = None
    live_obs_min_lineages: int = Field(default=10, ge=1)

    @property
    def platform_state_path(self) -> Path:
        return self.platform_a_state_file or self.demo_git_dir / ".platform-a.json"

    kb_repo_ids: tuple[str, ...] = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")
    fixtures_dir: Path = ROOT / "fixtures"
    seed_profile: Literal["multi", "legacy"] = "multi"
    eval_bundle_dir: Path = ROOT / ".local_runtime/bundles"
    eval_concurrency: int = Field(default=4, ge=1)
    eval_cross_scenario_tag: str = Field(default="cross_scenario", min_length=1)
    skill_repo_ids: tuple[str, ...] = ()
    s8_generic_repo: str = "mini_skill_repo"
    s8_enterprise_repo: str = "enterprise-configs"
    s8_verified_ref: str = "refs/bwd/seed"
    s8_verified_enterprise_ref: str = "refs/bwd/seed"
    s8_verified_eval_ref: str | None = None
    s8_sealed_path: str = "evals/ci-self-healing/sealed"
    s8_allowed_skips: tuple[str, ...] = ()
    s8_runtime_config: dict[str, str] = {}
    s8_repo_scopes: dict[str, str] = {
        "bwd-kb-alpha": "project:alpha/core",
        "bwd-kb-beta": "project:beta/web",
    }
    pattern_observation_weeks: int = Field(default=2, ge=2, le=4)
    pattern_drop_ratio: float = Field(default=0.5, gt=0, lt=1)
    pattern_rebound_ratio: float = Field(default=0.8, gt=0, le=1)
    weekly_audit_cap: int = Field(default=20, ge=1)
    weekly_audit_cap_mode: Literal["per_skill", "global"] = "per_skill"
    workbench_lock_warn_ms: int = Field(default=5000, ge=0)
    eval_fast_demo_mode: bool = False
    icode_bin: str = "icode"
    icode_agent: str = Field(default="default", min_length=1)
    discussion_mode: Literal["stub", "icode"] = "stub"
    discussion_agent: str = Field(default="BWD-Review", min_length=1)
    discussion_model: str | None = None
    discussion_queue: str = Field(default="celery", min_length=1)
    discussion_dir: Path = ROOT / ".local_runtime" / "discussions"
    discussion_timeout_sec: int = Field(default=180, ge=1, le=900)
    run_live_icode_smoke: bool = False

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # env_ignore_empty handles blank paths/DSNs. Preserve explicit per-adapter resets
        # above dotenv and secrets, while keeping constructor values at highest priority.
        env = cast(EnvSettingsSource, env_settings)
        normalize = str if env.case_sensitive else str.lower
        raw = {normalize(key): value for key, value in os.environ.items()}
        cleared = {
            field: None
            for field in cls.model_fields
            if field.endswith("_adapter") and raw.get(normalize(f"{env.env_prefix}{field}")) == ""
        }
        return (
            init_settings,
            EmptyAdapterEnvSettingsSource(settings_cls, cleared),
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @property
    def allowed_skill_repos(self) -> set[str]:
        return {self.s8_generic_repo, self.s8_enterprise_repo, *self.skill_repo_ids}

    @property
    def adapter_modes(self) -> dict[str, str]:
        column = 0 if self.adapter_mode == "mock" else 1
        return {
            name: getattr(self, f"{name}_adapter") or defaults[column]
            for name, defaults in ADAPTER_DEFAULTS.items()
        }

    @property
    def postgres_dsn(self) -> str:
        if self.database_url:
            return self.database_url.get_secret_value().replace(
                "postgresql+psycopg://", "postgresql://", 1
            )
        user = quote(self.pg_user, safe="")
        password = quote(self.pg_password.get_secret_value(), safe="")
        host = f"[{self.pg_host}]" if ":" in self.pg_host else self.pg_host
        return f"postgresql://{user}:{password}@{host}:{self.pg_port}/{quote(self.pg_database, '')}"

    def local_database(self) -> str:
        """Require an explicit local database for demo writes and disposable databases."""
        url = urlsplit(self.postgres_dsn)
        if (
            self.adapter_mode != "mock"
            or url.hostname not in ("127.0.0.1", "localhost", "::1")
            or url.query
            or not url.path.strip("/")
        ):
            raise ValueError("Expected an explicit local mock PostgreSQL database")
        return unquote(url.path.removeprefix("/"))

    @property
    def redis_dsn(self) -> str:
        if self.redis_url:
            return self.redis_url.get_secret_value()
        return f"redis://127.0.0.1:{self.redis_port}/0"

    @property
    def storage_url(self) -> str:
        return str(self.storage_endpoint or f"http://127.0.0.1:{self.storage_port}")

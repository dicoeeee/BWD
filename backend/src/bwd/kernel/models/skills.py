from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel.models.base import Base


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (
        CheckConstraint(
            "cardinality(supported_entry_scenarios) BETWEEN 1 AND 4 AND "
            "array_ndims(supported_entry_scenarios) = 1 AND "
            "array_position(supported_entry_scenarios, NULL) IS NULL AND "
            "supported_entry_scenarios <@ ARRAY['mr_pipeline', 'local_compile', "
            "'local_log_download', 'version_pipeline']::text[] AND "
            "cardinality(supported_entry_scenarios) = ('mr_pipeline' = "
            "ANY(supported_entry_scenarios))::int + ('local_compile' = "
            "ANY(supported_entry_scenarios))::int + ('local_log_download' = "
            "ANY(supported_entry_scenarios))::int + ('version_pipeline' = "
            "ANY(supported_entry_scenarios))::int",
            name="chk_skill_entries",
        ),
        CheckConstraint(
            "(eval_dir IS NULL) = (sealed_evidence_path IS NULL) AND (verified_eval_ref IS "
            "NULL OR eval_dir IS NOT NULL)",
            name="chk_skill_eval_paths",
        ),
        CheckConstraint(
            "enterprise_repo_id IS NOT NULL OR verified_enterprise_ref IS NULL",
            name="chk_skill_enterprise_ref",
        ),
        CheckConstraint(
            "access_scope ~ '^(internal-public|"
            "product:[[:alnum:]_-][[:alnum:]_.-]*|project:"
            "[[:alnum:]_-][[:alnum:]_.-]*/[[:alnum:]_-][[:alnum:]_.-]*)$'",
            name="chk_skill_access_scope",
        ),
        CheckConstraint("status IN ('active','archived')", name="chk_skill_status"),
    )

    skill_id: Mapped[str] = mapped_column(primary_key=True)
    display_name: Mapped[str]
    platform_a_name: Mapped[str] = mapped_column(unique=True)
    git_repo_id: Mapped[str]
    skill_dir: Mapped[str]
    verified_ref: Mapped[str] = mapped_column(server_default=text("'refs/bwd/seed'"))
    eval_dir: Mapped[str | None]
    sealed_evidence_path: Mapped[str | None]
    verified_eval_ref: Mapped[str | None]
    enterprise_repo_id: Mapped[str | None]
    verified_enterprise_ref: Mapped[str | None]
    allowed_skips: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    runtime_config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    supported_entry_scenarios: Mapped[list[str]]
    applicable_languages: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    applicable_build_tools: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    access_scope: Mapped[str] = mapped_column(server_default=text("'internal-public'"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class SkillBinding(Base):
    __tablename__ = "skill_bindings"
    __table_args__ = (
        CheckConstraint(
            "entry_scenario IN ('mr_pipeline', 'local_compile', 'local_log_download', "
            "'version_pipeline')",
            name="chk_binding_entry",
        ),
        CheckConstraint("status IN ('active','inactive')", name="chk_binding_status"),
        CheckConstraint(
            "(scope_level = 'global' AND product_id IS NULL AND project_id IS NULL AND repo_id "
            "IS NULL) OR (scope_level = 'product' AND product_id IS NOT NULL AND product_id <> "
            "'' AND project_id IS NULL AND repo_id IS NULL) OR (scope_level = 'project' AND "
            "product_id IS NOT NULL AND product_id <> '' AND project_id IS NOT NULL AND "
            "project_id <> '' AND repo_id IS NULL) OR (scope_level = 'repo' AND product_id IS "
            "NOT NULL AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND "
            "repo_id IS NOT NULL AND repo_id <> '')",
            name="chk_binding_scope",
        ),
        Index(
            "idx_skill_bindings_unique_active",
            "entry_scenario",
            "scope_level",
            "product_id",
            "project_id",
            "repo_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    binding_id: Mapped[str] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skills.skill_id", ondelete="RESTRICT"))
    entry_scenario: Mapped[str]
    scope_level: Mapped[str]
    product_id: Mapped[str | None]
    project_id: Mapped[str | None]
    repo_id: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))

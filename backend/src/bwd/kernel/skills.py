"""Skill configuration and deterministic matching, independent of persistence."""

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Self
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import validate_access_scope
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.enums import BindingLevel, BindingStatus, EntryScenario, SkillStatus

DEFAULT_SKILL = "ci-self-healing"
SKILL_REGISTRY_LOCK = "bwd:skill_registry"
Key = Annotated[str, Field(min_length=1, pattern=r"\S")]
AccessScope = Annotated[str, AfterValidator(validate_access_scope)]
LEVELS = tuple(BindingLevel)
_RESERVED_SEGMENTS = (".", "..", "resolve", "bindings", "all")


def addressable_id(value: str) -> str:
    if value in _RESERVED_SEGMENTS:
        raise ValueError("Reserved Skill registry path segment")
    return value


RegistryId = Annotated[
    str,
    Field(
        min_length=1,
        pattern=r"^[^\s/\\?#%\x00-\x1f\x7f-\x9f]+$",
        description="One URL path segment. Reserved names are resolve, bindings, all, . and ..",
        json_schema_extra={"not": {"enum": list(_RESERVED_SEGMENTS)}},
    ),
    AfterValidator(addressable_id),
]


class RegistryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)


def relative_path(value: str) -> str:
    RepoFileRef.relative_path(value)
    if ".git" in value.split("/"):
        raise ValueError("Git metadata cannot be a Skill path")
    return value


RelativePath = Annotated[str, AfterValidator(relative_path)]


def check_tree_path(tree: Path, relative: str) -> None:
    path = tree
    for part in relative_path(relative).split("/"):
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Symbolic link in Skill path: {relative}")
    if not path.is_dir():
        raise ValueError(f"Expected a directory in the verified Skill repository: {relative}")
    if any(child.is_symlink() for child in path.rglob("*")):
        raise ValueError(f"Symbolic link under Skill directory: {relative}")


def runtime_environment(config: dict[str, Any]) -> dict[str, str]:
    """Validate both registry input and older rows before constructing the S8 environment."""
    for name, value in config.items():
        if not name or "=" in name or "\0" in name:
            raise ValueError("Skill runtime keys must be nonempty and contain neither '=' nor NUL")
        if not isinstance(value, str) or "\0" in value:
            raise ValueError("Skill runtime values must be strings without NUL")
    return config


RuntimeEnvironment = Annotated[dict[str, str], AfterValidator(runtime_environment)]


class SkillPatch(RegistryRecord):
    display_name: Key | None = None
    git_repo_id: Key | None = None
    skill_dir: RelativePath | None = None
    verified_ref: Key | None = None
    eval_dir: RelativePath | None = None
    sealed_evidence_path: RelativePath | None = None
    verified_eval_ref: Key | None = None
    enterprise_repo_id: Key | None = None
    verified_enterprise_ref: Key | None = None
    allowed_skips: tuple[Key, ...] | None = None
    runtime_config_json: RuntimeEnvironment | None = None
    supported_entry_scenarios: tuple[EntryScenario, ...] | None = None
    applicable_languages: tuple[Key, ...] | None = None
    applicable_build_tools: tuple[Key, ...] | None = None
    access_scope: AccessScope | None = None
    status: SkillStatus | None = None


class SkillView(SkillPatch):
    # Stored registry keys predate the URL segment restrictions on new writes.
    skill_id: str
    platform_a_name: Key
    display_name: Key
    git_repo_id: Key
    skill_dir: RelativePath
    verified_ref: Key = "refs/bwd/seed"
    allowed_skips: tuple[Key, ...] = ()
    # Read pre-validation rows so reviewers can correct them through the registry.
    runtime_config_json: dict[str, Any] = Field(default_factory=dict)
    supported_entry_scenarios: tuple[EntryScenario, ...] = Field(min_length=1, max_length=4)
    applicable_languages: tuple[Key, ...] = ()
    applicable_build_tools: tuple[Key, ...] = ()
    access_scope: AccessScope = "internal-public"
    status: SkillStatus = SkillStatus.ACTIVE

    @model_validator(mode="after")
    def valid_config(self) -> Self:
        for ref in (self.verified_ref, self.verified_eval_ref, self.verified_enterprise_ref):
            if ref and ref.removeprefix("refs/tags/").startswith("candidate-"):
                raise ValueError("A candidate tag cannot attest its own verified baseline")
        if len(set(self.supported_entry_scenarios)) != len(self.supported_entry_scenarios):
            raise ValueError("Repeated entry scenario")
        if bool(self.eval_dir) != bool(self.sealed_evidence_path) or (
            self.verified_eval_ref and not self.eval_dir
        ):
            raise ValueError(
                "The offline suite requires an evaluation directory and sealed evidence"
            )
        if self.verified_enterprise_ref and not self.enterprise_repo_id:
            raise ValueError("Enterprise ref requires its repository")
        return self


class SkillDefinition(SkillView):
    skill_id: RegistryId
    runtime_config_json: RuntimeEnvironment = Field(default_factory=dict)


class BindingFields(RegistryRecord):
    entry_scenario: EntryScenario | None = None
    scope_level: BindingLevel | None = None
    product_id: Key | None = None
    project_id: Key | None = None
    repo_id: Key | None = None
    status: BindingStatus | None = None


class BindingPatch(BindingFields):
    expected_updated_at: datetime | None = None


class BindingConfig(BindingFields):
    binding_id: str
    entry_scenario: EntryScenario
    scope_level: BindingLevel
    status: BindingStatus = BindingStatus.ACTIVE

    @model_validator(mode="after")
    def valid_scope(self) -> Self:
        depth = LEVELS.index(self.scope_level)
        if any(bool(v) != (i < depth) for i, v in enumerate(self.coordinates)):
            raise ValueError("Scope identifiers do not match the binding level")
        return self

    @property
    def coordinates(self) -> tuple[str | None, ...]:
        return self.product_id, self.project_id, self.repo_id

    def covers(
        self,
        entry: EntryScenario,
        product_id: str | None,
        project_id: str | None,
        repo_id: str | None,
    ) -> bool:
        coords = (product_id, project_id, repo_id)
        return self.entry_scenario == entry and all(
            want is None or want == got for want, got in zip(self.coordinates, coords, strict=True)
        )

    def within(self, scope: str) -> bool:
        if scope == "internal-public":
            return True
        if scope.startswith("product:"):
            return self.product_id == scope.removeprefix("product:")
        return (self.product_id, self.project_id) == tuple(
            scope.removeprefix("project:").split("/")
        )

    def visible(self, who: TrustedCallerIdentity) -> bool:
        return (self.product_id is None or self.product_id in who.allowed_products) and (
            self.project_id is None or self.project_id in who.allowed_projects
        )


class BindingDefinition(BindingConfig):
    binding_id: RegistryId = Field(default_factory=lambda: uuid4().hex)


class BindingView(BindingConfig):
    skill_id: str
    created_at: datetime
    updated_at: datetime


class SkillDetail(SkillView):
    allowed_products: tuple[str, ...]
    allowed_projects: tuple[str, ...]
    is_bwd_reviewer: bool
    bindings: tuple[BindingView, ...]


def match_binding(
    bindings: Iterable[BindingView],
    entry: EntryScenario,
    product_id: str | None,
    project_id: str | None,
    repo_id: str | None,
) -> BindingView | None:
    return max(
        (
            b
            for b in bindings
            if b.status == "active" and b.covers(entry, product_id, project_id, repo_id)
        ),
        key=lambda b: LEVELS.index(b.scope_level),
        default=None,
    )


def resolve_skill_id(
    bindings: Iterable[BindingView],
    entry: EntryScenario,
    product_id: str | None,
    project_id: str | None,
    repo_id: str | None,
) -> str | None:
    match = match_binding(bindings, entry, product_id, project_id, repo_id)
    return match.skill_id if match else None

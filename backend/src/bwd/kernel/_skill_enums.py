from enum import StrEnum


class SkillResolutionSource(StrEnum):
    BA_EXPLICIT = "ba_explicit"
    BINDING_RESOLVED = "binding_resolved"
    LEGACY_DEFAULT = "legacy_default"


class SkillStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class BindingStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class BindingLevel(StrEnum):
    GLOBAL = "global"
    PRODUCT = "product"
    PROJECT = "project"
    REPO = "repo"


class SampleTier(StrEnum):
    GENERIC = "generic"
    PRODUCT = "product"
    PROJECT = "project"
    REPO = "repo"


class SampleGrade(StrEnum):
    P0_MUST_PASS = "p0_must_pass"
    P1_CORE = "p1_core"
    P2_EXTENDED = "p2_extended"

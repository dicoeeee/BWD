from pydantic import BaseModel, ConfigDict, Field

from bwd.kernel.digests import validate_access_scope


class TrustedCallerIdentity(BaseModel):
    """Grants come exclusively from the authentication provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: str = Field(min_length=1, pattern=r"\S")
    allowed_products: frozenset[str] = frozenset()
    allowed_projects: frozenset[str] = frozenset()
    is_bwd_reviewer: bool = False

    def can_read(self, access_scope: str | None) -> bool:
        try:
            scope = validate_access_scope(access_scope)
        except ValueError:
            return False
        if scope == "internal-public":
            return True
        product, separator, project = scope.split(":", 1)[1].partition("/")
        return product in self.allowed_products and (
            not separator or project in self.allowed_projects
        )

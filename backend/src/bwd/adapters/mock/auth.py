from collections.abc import Mapping

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ForbiddenError

_PRODUCTS = {"alpha": "core", "beta": "web", "gamma": "gateway"}


class MockHeaderAuth:
    """Local X-BWD-User selects a fixture identity. Grants come from the directory."""

    def resolve_caller(self, headers_or_ctx: Mapping[str, str]) -> TrustedCallerIdentity:
        users = [v for k, v in headers_or_ctx.items() if k.lower() == "x-bwd-user"]
        if len(users) != 1 or users[0] not in (*_PRODUCTS, "reviewer"):
            raise ForbiddenError("Expected a known local caller")
        user = users[0]
        reviewer = user == "reviewer"
        products = frozenset(_PRODUCTS if reviewer else [user])
        return TrustedCallerIdentity(
            user_id=user,
            allowed_products=products,
            allowed_projects=frozenset(_PRODUCTS[k] for k in products),
            is_bwd_reviewer=reviewer,
        )

    def resolve_user(self, user_id: str) -> TrustedCallerIdentity:
        return self.resolve_caller({"x-bwd-user": user_id})

from collections.abc import Mapping
from typing import Protocol

from bwd.kernel.auth import TrustedCallerIdentity


class AuthIdentityPort(Protocol):
    def resolve_caller(self, headers_or_ctx: Mapping[str, str]) -> TrustedCallerIdentity: ...

    def resolve_user(self, user_id: str) -> TrustedCallerIdentity: ...

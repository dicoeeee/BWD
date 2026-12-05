from collections.abc import Mapping

from bwd.kernel.auth import TrustedCallerIdentity


class EnterpriseSso:
    def resolve_caller(self, headers_or_ctx: Mapping[str, str]) -> TrustedCallerIdentity:
        raise NotImplementedError("EnterpriseSso is not configured")

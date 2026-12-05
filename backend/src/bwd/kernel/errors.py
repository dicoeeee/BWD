"""Shared exceptions independent of HTTP, ORM and adapter SDKs."""


class BwdError(Exception):
    code = "BWD_ERROR"

    def __init__(self, message: str, *, detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail if detail is not None else {}


class NotFoundError(BwdError):
    code = "NOT_FOUND"


class ForbiddenError(BwdError):
    code = "FORBIDDEN"


class ConflictError(BwdError):
    code = "CONFLICT"


class GitConflictError(ConflictError):
    code = "GIT_CONFLICT"


class PlatformATerminalError(BwdError):
    code = "PLATFORM_A_TERMINAL"


class PlatformATimeoutError(BwdError):
    code = "PLATFORM_A_TIMEOUT"

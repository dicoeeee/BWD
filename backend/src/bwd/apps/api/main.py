import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Mapping
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from bwd.apps.api.collector import collector_routes
from bwd.apps.api.evaluation import eval_routes
from bwd.apps.api.kb import kb_routes
from bwd.apps.api.releases import release_routes
from bwd.apps.api.skills import skill_routes
from bwd.apps.api.workbench import workbench_routes
from bwd.apps.bootstrap import build_probes, mock_faults_enabled
from bwd.domains.kb.facade import AdmissionError, BudgetExhausted, DeadlineExceeded
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.logging import configure_logging, request_id
from bwd.kernel.settings import Settings
from bwd.ports.readiness import ReadinessProbes

log = logging.getLogger(__name__)


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "degraded"]
    mock_faults_enabled: bool
    pg: bool
    redis: bool
    storage: bool
    adapter_modes: dict[str, str]


class ApiError(BaseModel):
    code: str
    message: str
    detail: dict[str, object]
    request_id: str


def identify_request(request: Request) -> str:
    identifier: str = (
        getattr(request.state, "request_id", None)
        or request.headers.get("x-request-id")
        or uuid4().hex
    )
    request.state.request_id = identifier
    return identifier


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    detail: dict[str, object],
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    identifier = identify_request(request)
    body = ApiError(code=code, message=message, detail=detail, request_id=identifier)
    response = JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)
    response.headers["X-Request-ID"] = identifier
    return response


async def checked(name: str, probe: Awaitable[bool]) -> bool:
    try:
        return await probe
    except Exception as error:
        # Driver exception text may contain credentials or internal endpoints.
        log.warning("Readiness check failed for %s (%s)", name, type(error).__name__)
        return False


def create_app(settings: Settings | None = None, probes: ReadinessProbes | None = None) -> FastAPI:
    config = settings if settings is not None else Settings()
    checks = probes if probes is not None else build_probes(config)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        configure_logging(config.log_level)
        yield

    error_schema = {
        "model": ApiError,
        "headers": {"X-Request-ID": {"required": True, "schema": {"type": "string"}}},
    }
    api = FastAPI(
        title="Build Weakness Dictionary",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        responses={status: error_schema for status in (404, 405, 422, 500)},
    )
    api.include_router(collector_routes(config), responses={403: error_schema})
    api.include_router(
        skill_routes(config), responses={403: error_schema, 404: error_schema, 409: error_schema}
    )
    api.include_router(workbench_routes(config), responses={403: error_schema, 409: error_schema})
    api.include_router(release_routes(config), responses={403: error_schema, 409: error_schema})
    api.include_router(eval_routes(config), responses={403: error_schema, 409: error_schema})
    api.include_router(
        kb_routes(config),
        responses={403: error_schema, 408: error_schema, 409: error_schema, 429: error_schema},
    )

    @api.middleware("http")
    async def identify(request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = request_id.set(identify_request(request))
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id.get()
            log.info("%s %s %d", request.method, request.url.path, response.status_code)
            return response
        finally:
            request_id.reset(token)

    @api.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        phrase = (
            HTTPStatus(exc.status_code).phrase if exc.status_code in HTTPStatus else "HTTP error"
        )
        if exc.status_code >= 500:
            message = phrase
            detail: dict[str, object] = {}
        else:
            message = exc.detail if isinstance(exc.detail, str) else phrase
            detail = exc.detail if isinstance(exc.detail, dict) else {}
        return error_response(
            request, exc.status_code, f"HTTP_{exc.status_code}", message, detail, exc.headers
        )

    @api.exception_handler(ForbiddenError)
    @api.exception_handler(NotFoundError)
    async def access_error(request: Request, exc: ForbiddenError | NotFoundError) -> JSONResponse:
        status = HTTPStatus.FORBIDDEN if isinstance(exc, ForbiddenError) else HTTPStatus.NOT_FOUND
        return error_response(request, status, exc.code, status.phrase, {})

    @api.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
        return error_response(
            request, 422, "VALIDATION_ERROR", "Request validation failed", {"errors": errors}
        )

    @api.exception_handler(ConflictError)
    async def conflict(request: Request, exc: ConflictError) -> JSONResponse:
        return error_response(request, 409, exc.code, exc.message, exc.detail)

    @api.exception_handler(BudgetExhausted)
    @api.exception_handler(DeadlineExceeded)
    async def budget_error(
        request: Request, exc: BudgetExhausted | DeadlineExceeded
    ) -> JSONResponse:
        return error_response(
            request,
            429 if isinstance(exc, BudgetExhausted) else 408,
            exc.code,
            exc.message,
            exc.detail,
        )

    @api.exception_handler(AdmissionError)
    async def invalid_kb(request: Request, exc: AdmissionError) -> JSONResponse:
        return error_response(request, 422, exc.code, exc.message, {})

    @api.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        return error_response(request, 500, "INTERNAL_SERVER_ERROR", "Internal server error", {})

    @api.get("/healthz")
    def healthz() -> Liveness:
        return Liveness()

    @api.get("/readyz", responses={503: {"model": Readiness, "description": "Dependency degraded"}})
    async def readyz(response: Response) -> Readiness:
        pg, redis, storage = await asyncio.gather(
            checked("pg", checks.pg()),
            checked("redis", asyncio.to_thread(checks.redis)),
            checked("storage", asyncio.to_thread(checks.storage)),
        )
        ready = pg and redis and storage
        response.status_code = 200 if ready else 503
        return Readiness(
            status="ready" if ready else "degraded",
            pg=pg,
            mock_faults_enabled=mock_faults_enabled(config),
            redis=redis,
            storage=storage,
            adapter_modes=config.adapter_modes,
        )

    return api


app = create_app()


if __name__ == "__main__":
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        app, host=settings.api_host, port=settings.api_port, log_config=None, access_log=False
    )

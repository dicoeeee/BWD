import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from starlette.middleware.base import RequestResponseEndpoint

from bwd.apps.bootstrap import build_probes
from bwd.kernel.logging import configure_logging, request_id
from bwd.kernel.settings import Settings
from bwd.ports.readiness import ReadinessProbes

log = logging.getLogger(__name__)


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "degraded"]
    pg: bool
    redis: bool
    storage: bool
    adapter_modes: dict[str, str]


def checked(name: str, probe: Callable[[], bool]) -> bool:
    try:
        return probe()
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

    api = FastAPI(
        title="Build Weakness Dictionary",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    @api.middleware("http")
    async def identify(request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = request_id.set(request.headers.get("x-request-id") or uuid4().hex)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id.get()
            log.info("%s %s %d", request.method, request.url.path, response.status_code)
            return response
        finally:
            request_id.reset(token)

    @api.get("/healthz")
    def healthz() -> Liveness:
        return Liveness()

    @api.get("/readyz", responses={503: {"model": Readiness, "description": "Dependency degraded"}})
    async def readyz(response: Response) -> Readiness:
        pg, redis, storage = await asyncio.gather(
            asyncio.to_thread(checked, "pg", checks.pg),
            asyncio.to_thread(checked, "redis", checks.redis),
            asyncio.to_thread(checked, "storage", checks.storage),
        )
        ready = pg and redis and storage
        response.status_code = 200 if ready else 503
        return Readiness(
            status="ready" if ready else "degraded",
            pg=pg,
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

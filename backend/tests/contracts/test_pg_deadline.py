import asyncio
import socket
from collections.abc import Generator
from contextlib import closing
from time import monotonic
from unittest.mock import AsyncMock, Mock

import httpx
import psycopg
import pytest
from psycopg import generators
from psycopg.waiting import Wait

from bwd.adapters.readiness import InfrastructureProbes
from bwd.apps.api.main import create_app
from bwd.kernel.settings import Settings


def test_connected_pg_without_query_reply_closes_on_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None, probe_timeout_seconds=2)
    probes = InfrastructureProbes(settings)
    monkeypatch.setattr(probes, "redis", lambda: True)
    monkeypatch.setattr(probes, "storage", lambda: True)

    def no_reply(_: object) -> Generator[Wait, object, None]:
        while True:
            yield Wait.R

    async def check() -> None:
        reader, peer = socket.socketpair()
        with closing(reader), closing(peer):
            connection = Mock()
            connection.pgconn.socket = reader.fileno()
            connection.close = AsyncMock(side_effect=reader.close)
            connect = AsyncMock(return_value=connection)
            monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
            monkeypatch.setattr(generators, "execute", no_reply)
            transport = httpx.ASGITransport(app=create_app(settings, probes))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                start = monotonic()
                async with asyncio.timeout(4):
                    response = await client.get("/readyz")
                elapsed = monotonic() - start
            assert response.status_code == 503
            body = response.json()
            assert (body["status"], body["pg"], body["redis"], body["storage"]) == (
                "degraded",
                False,
                True,
                True,
            )
            connect.assert_awaited_once()
            connection.pgconn.send_query.assert_called_once_with(b"SELECT 1")
            connection.close.assert_awaited_once()
            assert reader.fileno() == -1
            assert settings.probe_timeout_seconds - 0.1 <= elapsed < 3.5

    asyncio.run(check())

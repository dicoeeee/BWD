from dataclasses import dataclass, field

import httpx
import pytest

from bwd.apps.api.main import create_app
from bwd.kernel.settings import Settings

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Probes:
    failed: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)

    def check(self, name: str) -> bool:
        self.calls.append(name)
        if name in self.failed:
            raise ConnectionError("private connection information")
        return True

    async def pg(self) -> bool:
        return self.check("pg")

    def redis(self) -> bool:
        return self.check("redis")

    def storage(self) -> bool:
        return self.check("storage") and self.failed != {"missing_bucket"}


async def get(probes: Probes, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=create_app(Settings(_env_file=None), probes))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_liveness_never_contacts_dependencies() -> None:
    probes = Probes({"pg", "redis", "storage"})
    response = await get(probes, "/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert probes.calls == []


@pytest.mark.parametrize("failed", [set(), {"pg"}, {"redis"}, {"storage"}, {"pg", "redis"}])
async def test_readiness_reports_each_dependency(failed: set[str]) -> None:
    probes = Probes(failed)
    response = await get(probes, "/readyz")
    assert response.status_code == (503 if failed else 200)
    assert response.json() == {
        "status": "degraded" if failed else "ready",
        **{name: name not in failed for name in ("pg", "redis", "storage")},
        "adapter_modes": Settings(_env_file=None).adapter_modes,
        "mock_faults_enabled": True,
    }
    assert sorted(probes.calls) == ["pg", "redis", "storage"]
    assert "private connection information" not in response.text


async def test_missing_bucket_is_degraded() -> None:
    response = await get(Probes({"missing_bucket"}), "/readyz")
    assert response.status_code == 503
    assert response.json()["storage"] is False


async def test_openapi_documents_readiness_failure() -> None:
    schema = (await get(Probes(), "/openapi.json")).json()
    responses = schema["paths"]["/readyz"]["get"]["responses"]
    assert responses["503"]["content"] == responses["200"]["content"]

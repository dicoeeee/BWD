import httpx
import pytest
from starlette.exceptions import HTTPException

from bwd.apps.api.main import create_app

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("method", "url", "status"),
    [
        ("GET", "/unknown-path", 404),
        ("POST", "/healthz", 405),
        ("GET", "/validate?number=secret-input", 422),
        ("GET", "/unexpected", 500),
    ],
)
@pytest.mark.parametrize("caller_id", [None, "acceptance-request"])
async def test_error_contract(method: str, url: str, status: int, caller_id: str | None) -> None:
    app = create_app()

    @app.get("/validate")
    async def validate(number: int) -> int:
        return number

    @app.get("/unexpected")
    async def unexpected() -> None:
        raise RuntimeError("private failure details")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"X-Request-ID": caller_id} if caller_id else {}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, url, headers=headers)
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"code", "message", "detail", "request_id"}
    assert all(
        isinstance(body[key], str) and body[key] for key in ("code", "message", "request_id")
    )
    assert isinstance(body["detail"], dict)
    assert body["request_id"] == response.headers["X-Request-ID"]
    if caller_id:
        assert body["request_id"] == caller_id
    if status == 405:
        assert "GET" in response.headers["allow"]
    if status == 422:
        assert "number" in str(body["detail"])
    assert "secret-input" not in response.text
    assert "private failure details" not in response.text


async def test_explicit_5xx_http_exception_uses_generic_message() -> None:
    app = create_app()

    @app.get("/explicit-500")
    async def explicit_500() -> None:
        raise HTTPException(status_code=500, detail="private backend failure")

    @app.get("/explicit-502")
    async def explicit_502() -> None:
        raise HTTPException(status_code=502, detail={"dsn": "secret"})

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for path, expected_status, expected_phrase in (
            ("/explicit-500", 500, "Internal Server Error"),
            ("/explicit-502", 502, "Bad Gateway"),
        ):
            response = await client.get(path, headers={"X-Request-ID": "req-5xx"})
            assert response.status_code == expected_status
            body = response.json()
            assert body == {
                "code": f"HTTP_{expected_status}",
                "message": expected_phrase,
                "detail": {},
                "request_id": "req-5xx",
            }
            assert "private backend failure" not in response.text
            assert "secret" not in response.text


async def test_openapi_describes_error_envelope_and_request_header() -> None:
    schema = create_app().openapi()
    for operation in ("/healthz", "/readyz"):
        responses = schema["paths"][operation]["get"]["responses"]
        for status in ("404", "405", "422", "500"):
            error = responses[status]
            assert error["content"]["application/json"]["schema"]["$ref"] == (
                "#/components/schemas/ApiError"
            )
            assert error["headers"]["X-Request-ID"]["schema"]["type"] == "string"
            assert error["headers"]["X-Request-ID"]["required"] is True
    assert set(schema["components"]["schemas"]["ApiError"]["required"]) == {
        "code",
        "message",
        "detail",
        "request_id",
    }

"""S12: API responses cannot become executable documents or enable framing.

S12-WEB-01: no cache stores them and no foreign origin may read them.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlplus.app import create_app
from sqlplus.config import load_settings
from starlette.responses import StreamingResponse

CROSS_ORIGIN = "https://evil.example"


def _cors_grants(response) -> list[str]:
    return sorted(
        name for name in response.headers if name.lower().startswith("access-control-")
    )


@pytest.mark.parametrize(
    "origin", [None, "http://localhost:5173", "https://reports.example.test"]
)
@pytest.mark.parametrize(
    "path,status",
    [
        ("/health/live", 200),
        ("/missing", 404),
        ("/health/live%0A", 404),
        ("/failure", 500),
        ("/stream", 200),
    ],
)
def test_response_security_profile(origin: str | None, path: str, status: int) -> None:
    settings = load_settings().model_copy(update={"public_origin": origin})
    app = create_app(settings)

    @app.get("/failure")
    def failure() -> None:
        raise RuntimeError("private-error-sentinel")

    @app.get("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            iter([b'{"n":1}\n', b'{"n":2}\n']), media_type="application/x-ndjson"
        )

    # No lifespan needed: these routes do not use a database.
    client = TestClient(app, base_url="http://internal.test")
    response = client.get(
        path, headers={"X-Forwarded-Proto": "https", "Forwarded": "proto=https"}
    )
    assert response.status_code == status
    assert (
        response.headers.get("content-security-policy")
        == "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("cache-control") == "no-store"
    if origin and origin.startswith("https://"):
        assert response.headers.get("strict-transport-security") == "max-age=31536000"
    else:
        assert "strict-transport-security" not in response.headers
    assert "private-error-sentinel" not in response.text
    if path == "/stream":
        assert response.content == b'{"n":1}\n{"n":2}\n'
        assert response.headers["content-type"] == "application/x-ndjson"


def test_cors_preflight_is_unknown_and_nothing_grants_a_foreign_read() -> None:
    # No lifespan needed: neither request reaches a handler that uses a database.
    client = TestClient(create_app(load_settings()), base_url="http://internal.test")
    preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": CROSS_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, x-csrf-token",
        },
    )
    assert preflight.status_code == 404
    assert preflight.json()["error_class"] == "not_found"
    assert "allow" not in preflight.headers
    assert _cors_grants(preflight) == []
    read = client.get("/health/live", headers={"Origin": CROSS_ORIGIN})
    assert read.status_code == 200
    assert _cors_grants(read) == []

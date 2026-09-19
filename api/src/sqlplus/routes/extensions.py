"""Extensions runtime endpoints (docs/API.md «Extensions runtime»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router

router = stub_router(
    "extensions",
    [
        Op("GET", "/api/v1/extensions", 200, (400, 401, 403, 503)),
        Op("POST", "/api/ext/{kind}/v1/ask", 200, (400, 401, 403, 404, 503)),
    ],
)

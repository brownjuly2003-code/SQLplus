"""Catalog endpoints (docs/API.md «Catalog»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router

router = stub_router(
    "catalog",
    [
        Op("GET", "/api/v1/reports", 200, (400, 401, 503)),
        Op("POST", "/api/v1/reports", 201, (400, 401, 403, 404, 409, 503)),
        Op("GET", "/api/v1/reports/{slug}", 200, (401, 403, 404, 503)),
        Op("GET", "/api/v1/connections", 200, (400, 401, 403, 503)),
    ],
)

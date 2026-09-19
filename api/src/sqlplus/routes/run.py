"""Run and drill endpoints (docs/API.md «Run и drill»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router

EXECUTION_ERRORS = (400, 401, 403, 404, 409, 422, 502, 503, 504)

router = stub_router(
    "run",
    [
        Op("POST", "/api/v1/reports/{slug}/run", 200, EXECUTION_ERRORS),
        Op("POST", "/api/v1/reports/{slug}/drill", 200, EXECUTION_ERRORS),
        Op("GET", "/api/v1/runs/{trace_id}", 200, (401, 403, 404, 503)),
    ],
)

"""Auth endpoints (docs/API.md «Auth»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router

router = stub_router(
    "auth",
    [
        Op("POST", "/api/v1/auth/login", 200, (400, 401, 423, 503)),
        Op("POST", "/api/v1/auth/logout", 204, (401, 403, 503)),
        Op("POST", "/api/v1/auth/logout-all", 204, (401, 403, 503)),
        Op("GET", "/api/v1/auth/me", 200, (401, 503)),
        Op("GET", "/api/v1/auth/csrf", 200, (401, 503)),
        Op("PUT", "/api/v1/auth/password", 200, (400, 401, 403, 503)),
        Op("POST", "/api/v1/auth/password/reset", 204, (400, 503)),
    ],
)

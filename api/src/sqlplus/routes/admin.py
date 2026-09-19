"""Admin endpoints (docs/API.md «Admin»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router

ADMIN = "/api/v1/admin"
USER = f"{ADMIN}/users/{{user_id}}"
CONNECTION = f"{ADMIN}/connections/{{connection_id}}"
EXTENSION = f"{ADMIN}/extensions/{{extension_id}}"

router = stub_router(
    "admin",
    [
        Op("GET", f"{ADMIN}/users", 200, (400, 401, 403, 503)),
        Op("POST", f"{ADMIN}/users", 201, (400, 401, 403, 409, 503)),
        Op("PATCH", USER, 200, (400, 401, 403, 404, 409, 503)),
        Op("POST", f"{USER}/reset-link", 201, (400, 401, 403, 404, 503)),
        Op("GET", f"{ADMIN}/connections", 200, (400, 401, 403, 503)),
        Op("POST", f"{ADMIN}/connections", 201, (400, 401, 403, 409, 503, 504)),
        Op("GET", CONNECTION, 200, (401, 403, 404, 503)),
        Op("PATCH", CONNECTION, 200, (400, 401, 403, 404, 409, 503)),
        Op("POST", f"{CONNECTION}/test", 200, (401, 403, 404, 503, 504)),
        Op("POST", f"{CONNECTION}/grant-audit", 200, (401, 403, 404, 503, 504)),
        Op("GET", f"{CONNECTION}/acl", 200, (401, 403, 404, 503)),
        Op("PUT", f"{CONNECTION}/acl", 200, (400, 401, 403, 404, 503)),
        Op("GET", f"{ADMIN}/runs", 200, (400, 401, 403, 503)),
        Op("GET", f"{ADMIN}/extensions", 200, (400, 401, 403, 503)),
        Op("POST", f"{ADMIN}/extensions", 201, (400, 401, 403, 409, 503)),
        Op("GET", EXTENSION, 200, (401, 403, 404, 503)),
        Op("PATCH", EXTENSION, 200, (400, 401, 403, 404, 409, 503)),
        Op("DELETE", EXTENSION, 204, (401, 403, 404, 409, 503)),
        Op("POST", f"{ADMIN}/retention/purge", 200, (400, 401, 403, 503)),
    ],
)

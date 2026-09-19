"""Authoring endpoints (docs/API.md «Authoring»)."""

from __future__ import annotations

from sqlplus.routes.base import Op, stub_router
from sqlplus.routes.run import EXECUTION_ERRORS

REPORT = "/api/v1/reports/{slug}"

router = stub_router(
    "authoring",
    [
        Op("GET", f"{REPORT}/draft", 200, (401, 403, 404, 503)),
        Op("PUT", f"{REPORT}/draft", 200, (400, 401, 403, 404, 409, 503)),
        Op("POST", f"{REPORT}/preview", 200, EXECUTION_ERRORS),
        Op("POST", f"{REPORT}/seal", 201, (400, 401, 403, 404, 409, 422, 503)),
        Op("POST", f"{REPORT}/publish", 200, (400, 401, 403, 404, 409, 503)),
        Op("POST", f"{REPORT}/retire", 200, (400, 401, 403, 404, 409, 503)),
        Op("GET", f"{REPORT}/acl", 200, (401, 403, 404, 503)),
        Op("GET", f"{REPORT}/acl/principals", 200, (400, 401, 403, 404, 503)),
        Op("PUT", f"{REPORT}/acl", 200, (400, 401, 403, 404, 409, 503)),
        Op("GET", f"{REPORT}/history", 200, (400, 401, 403, 404, 503)),
        Op("GET", f"{REPORT}/revisions/{{revision_id}}", 200, (401, 403, 404, 503)),
        Op(
            "GET",
            f"{REPORT}/revisions/{{revision_id}}/diff",
            200,
            (400, 401, 403, 404, 503),
        ),
        Op("POST", f"{REPORT}/rollback", 200, (400, 401, 403, 404, 409, 503)),
    ],
)

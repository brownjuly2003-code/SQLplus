"""Authoring endpoints (docs/API.md «Authoring»)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request, Response

from sqlplus.app import UTF8JSONResponse
from sqlplus.db import assist_connection
from sqlplus.report_drafts import editable_draft
from sqlplus.routes.base import Op, stub_router
from sqlplus.routes.run import EXECUTION_ERRORS
from sqlplus.sessions import Principal, require_guard

REPORT = "/api/v1/reports/{slug}"


async def _draft_stage(request: Request, principal: Principal) -> None:
    async with assist_connection(request.app.state.assist_pool) as conn:
        request.state.editable_draft = await editable_draft(
            conn, request.path_params["slug"], principal
        )


_DRAFT_GUARD = require_guard("author", "admin", stages=(_draft_stage,))


async def get_draft(
    request: Request,
    principal: Annotated[Principal, Depends(_DRAFT_GUARD)],
) -> Response:
    del principal
    return UTF8JSONResponse(request.state.editable_draft)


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
    handlers={("GET", f"{REPORT}/draft"): get_draft},
)

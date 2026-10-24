"""Extensions runtime endpoints (docs/API.md «Extensions runtime»)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, Request, Response
from pydantic import BaseModel

from sqlplus import cursors
from sqlplus.app import UTF8JSONResponse, api_error, service_unavailable
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.routes.base import Op, stub_router
from sqlplus.routes.extension_guard import ExtAskRequest, ask
from sqlplus.sessions import Principal, require_role


class EnabledExtension(BaseModel):
    extension_id: str
    kind: Literal["nl"]
    name: str


class EnabledExtensionPage(BaseModel):
    items: list[EnabledExtension]
    next_cursor: str | None


async def list_enabled(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("author", "admin"))],
) -> Response:
    del principal
    query = request.query_params
    if any(
        key not in {"kind", "limit", "cursor"} or len(query.getlist(key)) != 1
        for key in query
    ):
        raise api_error(400)
    kind = query.get("kind")
    if kind is not None and kind != "nl":
        raise api_error(400)
    raw_limit = query.get("limit", "50")
    significant = raw_limit.lstrip("0") or "0"
    if (
        not raw_limit.isascii()
        or not raw_limit.isdecimal()
        or len(significant) > 3
        or not 1 <= int(significant) <= 100
    ):
        raise api_error(400)
    limit = int(significant)
    filters = {"kind": kind}
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    clauses = ["enabled=true"]
    params: dict[str, object] = {"limit": limit + 1}
    if kind is not None:
        clauses.append("kind=%(kind)s")
        params["kind"] = kind
    if "cursor" in query:
        try:
            last_kind, last_name, last_id = cursors.decode(
                master, "extensions", filters, query["cursor"], key_parts=3
            )
        except cursors.CursorInvalid:
            raise api_error(400) from None
        clauses.append(
            "(kind, lower(name), id) > (%(last_kind)s, %(last_name)s, %(last_id)s)"
        )
        params.update(last_kind=last_kind, last_name=last_name, last_id=last_id)
    async with assist_connection(request.app.state.assist_pool) as conn:
        cursor = await conn.execute(
            "SELECT id, kind, name, lower(name) FROM extension WHERE "
            + " AND ".join(clauses)
            + " ORDER BY kind, lower(name), id LIMIT %(limit)s",
            params,
        )
        rows = await cursor.fetchall()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            master, "extensions", filters, (last[1], last[3], last[0])
        )
    return UTF8JSONResponse(
        {
            "items": [
                {"extension_id": str(row[0]), "kind": row[1], "name": row[2]}
                for row in page
            ],
            "next_cursor": next_cursor,
        }
    )


router = stub_router(
    "extensions",
    [
        Op(
            "GET",
            "/api/v1/extensions",
            200,
            (400, 401, 403, 503),
            success_model=EnabledExtensionPage,
        ),
        Op(
            "POST",
            "/api/ext/{kind}/v1/ask",
            200,
            (400, 401, 403, 404, 503),
            ExtAskRequest,
        ),
    ],
    handlers={
        ("GET", "/api/v1/extensions"): list_enabled,
        ("POST", "/api/ext/{kind}/v1/ask"): ask,
    },
)

"""One explicit retention batch; no background deletion or client cutoff."""

from datetime import timedelta
from typing import Annotated, Literal

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from sqlplus.app import UTF8JSONResponse, api_error, service_unavailable
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.sessions import Principal, require_role
from sqlplus.strict_json import read_strict_body


class PurgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    entity: Literal["run", "session"]
    batch_size: Annotated[StrictInt, Field(ge=1, le=10_000)] = 1000
    dry_run: StrictBool = False


class PurgeResult(BaseModel):
    entity: Literal["run", "session"]
    keep_days: int
    cutoff: str
    matched: int
    deleted: int
    has_more: bool


async def purge(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, PurgeRequest)
    # Only these server-owned SQL fragments can reach identifier positions.
    if body.entity == "run":
        table, key, expiry = "run", "trace_id", "finished_at"
        predicate = "status <> 'running' AND finished_at < %(cutoff)s"
    else:
        table, key = "session", "id"
        expiry = "LEAST(expires_at, idle_expires_at)"
        predicate = f"{expiry} < %(cutoff)s"
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        cursor = await conn.execute(
            "SELECT keep_days FROM retention_policy WHERE entity=%s", (body.entity,)
        )
        policy = await cursor.fetchone()
        if policy is None:
            raise service_unavailable()
        keep_days = policy[0]
        cutoff = request.app.state.clock() - timedelta(days=keep_days)
        params = {"cutoff": cutoff, "limit": body.batch_size}
        locking = "" if body.dry_run else " FOR UPDATE SKIP LOCKED"
        cursor = await conn.execute(
            f"SELECT {key} FROM {table} WHERE {predicate} "
            f"ORDER BY {expiry}, {key} LIMIT %(limit)s{locking}",
            params,
        )
        selected = [row[0] for row in await cursor.fetchall()]
        deleted = 0
        if not body.dry_run and selected:
            cursor = await conn.execute(
                f"DELETE FROM {table} WHERE {key} = ANY(%s)", (selected,)
            )
            deleted = cursor.rowcount
        # Include locked eligible rows: another explicit request may remove them.
        cursor = await conn.execute(
            f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {predicate} "
            f"AND NOT ({key} = ANY(%(selected)s)))",
            {"cutoff": cutoff, "selected": selected},
        )
        has_more = (await cursor.fetchone())[0]
    return UTF8JSONResponse(
        {
            "entity": body.entity,
            "keep_days": keep_days,
            "cutoff": rfc3339(cutoff),
            "matched": len(selected),
            "deleted": deleted,
            "has_more": has_more,
        }
    )

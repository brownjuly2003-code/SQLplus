"""One explicit retention batch; no background deletion or client cutoff."""

from typing import Annotated, Literal

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from sqlplus.app import UTF8JSONResponse, api_error, service_unavailable
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.retention import RetentionPolicyMissing, purge_batch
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
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        try:
            batch = await purge_batch(
                conn,
                entity=body.entity,
                batch_size=body.batch_size,
                dry_run=body.dry_run,
                now=request.app.state.clock(),
            )
        except RetentionPolicyMissing:
            raise service_unavailable() from None
    return UTF8JSONResponse(
        {
            "entity": batch.entity,
            "keep_days": batch.keep_days,
            "cutoff": rfc3339(batch.cutoff),
            "matched": batch.matched,
            "deleted": batch.deleted,
            "has_more": batch.has_more,
        }
    )

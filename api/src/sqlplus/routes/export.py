"""Export endpoint (docs/API.md «Export»)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from sqlplus.app import access_denied, api_error
from sqlplus.execution import CsvOptions
from sqlplus.report_access import PublishedView, published_view_stage
from sqlplus.routes.base import Op, stub_router
from sqlplus.routes.run import EXECUTION_ERRORS, _execute, _ROLES, _RunSortBody
from sqlplus.sessions import Principal, require_guard
from sqlplus.strict_json import read_strict_body


class ExportRequest(BaseModel):
    """The body of a view without a page: an export has no offset or page size."""

    model_config = ConfigDict(extra="forbid", strict=True)

    parameters: dict[str, object]
    sort: list[_RunSortBody] = Field(default_factory=list)
    bom: StrictBool = False


async def _export_stage(request: Request, _principal: Principal) -> None:
    """After `can_view`: `can_export` and a revision that allows export.

    Each missing right is the same denial, raised before a run row exists.
    """
    view: PublishedView = request.state.published_view
    if not (view.can_export and view.export_allowed):
        raise access_denied()


_EXPORT_GUARD = require_guard(*_ROLES, stages=(published_view_stage, _export_stage))


async def export_report(
    request: Request, principal: Annotated[Principal, Depends(_EXPORT_GUARD)]
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, ExportRequest)
    return await _execute(
        request,
        principal,
        request.state.published_view,
        kind="export",
        parameters=body.parameters,
        sort=body.sort,
        offset=0,
        runtime={},
        csv=CsvOptions(bom=body.bom),
    )


router = stub_router(
    "export",
    [Op("POST", "/api/v1/reports/{slug}/export", 200, EXECUTION_ERRORS)],
    handlers={("POST", "/api/v1/reports/{slug}/export"): export_report},
)

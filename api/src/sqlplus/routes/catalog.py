"""Catalog endpoints (docs/API.md «Catalog»)."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import Depends, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, StrictStr, field_validator

from sqlplus.app import ApiError, UTF8JSONResponse, access_denied
from sqlplus.connection_acl import can_use
from sqlplus.db import assist_connection
from sqlplus.report_drafts import editable_draft
from sqlplus.routes.base import BIGINT_REGEX, SLUG_REGEX, Op, stub_router
from sqlplus.sessions import Principal, require_guard
from sqlplus.strict_json import read_strict_body


class CreateReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    connection_id: StrictStr
    slug: StrictStr
    title: StrictStr
    description: StrictStr = ""
    folder: StrictStr = ""

    @field_validator("connection_id")
    @classmethod
    def valid_connection_id(cls, value: str) -> str:
        if re.fullmatch(f"(?:{BIGINT_REGEX})", value) is None:
            raise ValueError("invalid connection id")
        return value

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value: str) -> str:
        if re.fullmatch(SLUG_REGEX, value) is None:
            raise ValueError("invalid slug")
        return value

    @field_validator("title")
    @classmethod
    def valid_title(cls, value: str) -> str:
        if not 1 <= len(value.strip(" ")) <= 256:
            raise ValueError("invalid title")
        return value

    @field_validator("folder")
    @classmethod
    def valid_folder(cls, value: str) -> str:
        if len(value) > 512:
            raise ValueError("invalid folder")
        return value


async def _create_stage(request: Request, principal: Principal) -> None:
    body = await read_strict_body(request, CreateReportRequest)
    if not await can_use(request, principal, int(body.connection_id)):
        raise access_denied()
    request.state.create_report = body


_CREATE_GUARD = require_guard("author", "admin", stages=(_create_stage,))


async def create_report(
    request: Request,
    principal: Annotated[Principal, Depends(_CREATE_GUARD)],
) -> Response:
    body: CreateReportRequest = request.state.create_report
    params = {
        "connection_id": int(body.connection_id),
        "slug": body.slug,
        "title": body.title,
        "description": body.description,
        "folder": body.folder,
        "user_id": principal.user_id,
        "role": principal.role,
    }
    try:
        async with (
            assist_connection(request.app.state.assist_pool) as conn,
            conn.transaction(),
        ):
            allowed = await (
                await conn.execute(
                    "SELECT c.id FROM connection c JOIN connection_acl a "
                    "ON a.connection_id = c.id AND a.can_use "
                    "AND (a.user_id = %(user_id)s OR a.role = %(role)s) "
                    "WHERE c.id = %(connection_id)s AND c.is_active "
                    "FOR SHARE OF c, a",
                    params,
                )
            ).fetchone()
            if allowed is None:
                raise access_denied()
            report_id = await (
                await conn.execute(
                    "INSERT INTO report (connection_id, slug, title, description, "
                    "folder, owner_id) VALUES (%(connection_id)s, %(slug)s, "
                    "%(title)s, %(description)s, %(folder)s, %(user_id)s) "
                    "RETURNING id",
                    params,
                )
            ).fetchone()
            assert report_id is not None
            await conn.execute(
                "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
                (report_id[0], principal.user_id),
            )
            await conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_view, "
                "can_view_pii, can_export, can_edit, can_publish, can_manage_acl) "
                "VALUES (%s, %s, true, true, true, true, true, true)",
                (report_id[0], principal.user_id),
            )
            draft = await editable_draft(conn, body.slug, principal)
    except UniqueViolation:
        raise ApiError(409, "conflict", "Конфликт", "resource.conflict") from None
    return UTF8JSONResponse(
        draft,
        status_code=201,
        headers={"Location": f"/api/v1/reports/{body.slug}/draft"},
    )


router = stub_router(
    "catalog",
    [
        Op("GET", "/api/v1/reports", 200, (400, 401, 503)),
        Op("POST", "/api/v1/reports", 201, (400, 401, 403, 404, 409, 503)),
        Op("GET", "/api/v1/reports/{slug}", 200, (401, 403, 404, 503)),
        Op("GET", "/api/v1/connections", 200, (400, 401, 403, 503)),
    ],
    handlers={("POST", "/api/v1/reports"): create_report},
)

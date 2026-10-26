"""Catalog endpoints (docs/API.md «Catalog»)."""

from __future__ import annotations

import re
from typing import Annotated, cast

from fastapi import Depends, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, StrictStr, field_validator

from sqlplus import cursors
from sqlplus.app import (
    ApiError,
    UTF8JSONResponse,
    access_denied,
    api_error,
    service_unavailable,
)
from sqlplus.clock import rfc3339
from sqlplus.connection_acl import can_use
from sqlplus.cursors import CursorInvalid
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.report_drafts import editable_draft
from sqlplus.routes.base import BIGINT_REGEX, SLUG_REGEX, Op, stub_router
from sqlplus.schemas import ReportPage, ReportView
from sqlplus.sessions import Principal, require_guard, require_role
from sqlplus.strict_json import is_contract_text, read_strict_body

_CHOICE_ENDPOINT = "connections.choice"
_CATALOG_ENDPOINT = "reports.catalog"
_CARD_SELECT = (
    "SELECT r.id, r.slug, r.title, r.description, r.folder, "
    "r.owner_id, r.created_at, r.published_revision_id, "
    "EXISTS (SELECT 1 FROM publication_event pe WHERE pe.report_id = r.id "
    "AND pe.action = 'retire'), "
    "COALESCE(caps.can_view, false), "
    "COALESCE(caps.can_view_pii, false), "
    "COALESCE(caps.can_export, false), "
    "COALESCE(caps.can_edit, false), "
    "COALESCE(caps.can_publish, false), "
    "COALESCE(caps.can_manage_acl, false), "
    "COALESCE((SELECT max(d.started_at) FROM run d "
    "WHERE d.revision_id = r.published_revision_id "
    "AND d.error_class = 'schema_drift'), '-infinity'::timestamptz) "
    "> COALESCE((SELECT max(s.started_at) FROM run s "
    "WHERE s.revision_id = r.published_revision_id "
    "AND s.status = 'succeeded' "
    "AND s.schema_fingerprint_seen = rev.schema_fingerprint), "
    "'-infinity'::timestamptz), lower(r.folder), lower(r.title) "
    "FROM report r LEFT JOIN report_revision rev "
    "ON rev.id = r.published_revision_id "
    "LEFT JOIN LATERAL (SELECT bool_or(a.can_view) AS can_view, "
    "bool_or(a.can_view_pii) AS can_view_pii, "
    "bool_or(a.can_export) AS can_export, "
    "bool_or(a.can_edit) AS can_edit, "
    "bool_or(a.can_publish) AS can_publish, "
    "bool_or(a.can_manage_acl) AS can_manage_acl "
    "FROM report_acl a WHERE a.report_id = r.id "
    "AND (a.user_id = %(user_id)s OR a.role = %(role)s)) caps ON true"
)


def _report_card(row: tuple[object, ...]) -> dict[str, object]:
    capabilities = dict(
        zip(
            (
                "can_view",
                "can_view_pii",
                "can_export",
                "can_edit",
                "can_publish",
                "can_manage_acl",
            ),
            (bool(value) for value in row[9:15]),
            strict=True,
        )
    )
    status = "published" if row[7] is not None else "retired" if row[8] else "draft"
    return {
        "report_id": str(row[0]),
        "slug": row[1],
        "title": row[2],
        "description": row[3],
        "folder": row[4],
        "owner_id": str(row[5]),
        "status": status,
        "published_revision_id": None if row[7] is None else str(row[7]),
        "schema_drift": bool(row[15]),
        "capabilities": capabilities,
        "created_at": rfc3339(row[6]),
    }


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
        if re.fullmatch(SLUG_REGEX, value) is None or value.lower() == "new":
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


def _choice_query(request: Request) -> tuple[int, str | None, str | None]:
    allowed = {"limit", "search", "cursor"}
    if any(key not in allowed for key in request.query_params):
        raise api_error(400)
    values = {}
    for key in allowed:
        found = request.query_params.getlist(key)
        if len(found) > 1:
            raise api_error(400)
        values[key] = found[0] if found else None
    limit_raw = values["limit"]
    if limit_raw is None:
        limit = 50
    elif not limit_raw.isascii() or not limit_raw.isdecimal():
        raise api_error(400)
    else:
        significant = limit_raw.lstrip("0") or "0"
        if len(significant) > 3:
            raise api_error(400)
        limit = int(significant)
    if not 1 <= limit <= 100:
        raise api_error(400)
    search = values["search"]
    if search is not None and (
        not 1 <= len(search) <= 256 or not is_contract_text(search)
    ):
        raise api_error(400)
    cursor = values["cursor"]
    if cursor is not None and not cursor:
        raise api_error(400)
    return limit, search, cursor


def _catalog_query(
    request: Request,
) -> tuple[int, str | None, str | None, str | None, str | None]:
    allowed = {"folder", "status", "search", "limit", "cursor"}
    if any(key not in allowed for key in request.query_params):
        raise api_error(400)
    values = {}
    for key in allowed:
        found = request.query_params.getlist(key)
        if len(found) > 1:
            raise api_error(400)
        values[key] = found[0] if found else None
    limit_raw = values["limit"]
    if limit_raw is None:
        limit = 50
    elif not limit_raw.isascii() or not limit_raw.isdecimal():
        raise api_error(400)
    else:
        significant = limit_raw.lstrip("0") or "0"
        if len(significant) > 3:
            raise api_error(400)
        limit = int(significant)
    if not 1 <= limit <= 100:
        raise api_error(400)
    folder = values["folder"]
    if folder is not None and (len(folder) > 512 or not is_contract_text(folder)):
        raise api_error(400)
    status = values["status"]
    if status is not None and status not in {"published", "draft", "retired"}:
        raise api_error(400)
    search = values["search"]
    if search is not None and (
        not 1 <= len(search) <= 256 or not is_contract_text(search)
    ):
        raise api_error(400)
    cursor = values["cursor"]
    if cursor is not None and not cursor:
        raise api_error(400)
    return limit, folder, status, search, cursor


async def list_reports(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("viewer", "author", "admin"))],
) -> Response:
    limit, folder, status, search, cursor_value = _catalog_query(request)
    filters = {"folder": folder, "status": status, "search": search}
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    cursor_key: tuple[str, str, int] | None = None
    if cursor_value is not None:
        try:
            cursor_key = cast(
                tuple[str, str, int],
                cursors.decode(
                    master, _CATALOG_ENDPOINT, filters, cursor_value, key_parts=3
                ),
            )
        except CursorInvalid:
            raise api_error(400) from None

    params: dict[str, object] = {
        "user_id": principal.user_id,
        "role": principal.role,
        "limit": limit + 1,
    }
    if principal.role == "viewer":
        clauses = [
            "r.published_revision_id IS NOT NULL",
            "COALESCE(caps.can_view, false)",
        ]
    else:
        clauses = [
            (
                "(COALESCE(caps.can_edit, false) OR ("
                "r.published_revision_id IS NOT NULL AND "
                "COALESCE(caps.can_view, false)))"
            )
        ]
    if folder is not None:
        clauses.append("lower(r.folder) = lower(%(folder)s)")
        params["folder"] = folder
    if status == "published":
        clauses.append("r.published_revision_id IS NOT NULL")
    elif status == "draft":
        clauses.append("r.published_revision_id IS NULL")
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM publication_event pe "
            "WHERE pe.report_id = r.id AND pe.action = 'retire')"
        )
    elif status == "retired":
        clauses.append("r.published_revision_id IS NULL")
        clauses.append(
            "EXISTS (SELECT 1 FROM publication_event pe "
            "WHERE pe.report_id = r.id AND pe.action = 'retire')"
        )
    if search is not None:
        clauses.append(
            "(strpos(lower(r.slug), lower(%(search)s)) > 0 OR "
            "strpos(lower(r.title), lower(%(search)s)) > 0 OR "
            "strpos(lower(r.description), lower(%(search)s)) > 0)"
        )
        params["search"] = search
    if cursor_key is not None:
        clauses.append(
            "(lower(r.folder), lower(r.title), r.id) > "
            "(%(cursor_folder)s, %(cursor_title)s, %(cursor_id)s)"
        )
        params["cursor_folder"], params["cursor_title"], params["cursor_id"] = (
            cursor_key
        )
    async with assist_connection(request.app.state.assist_pool) as conn:
        rows = await (
            await conn.execute(
                _CARD_SELECT
                + " WHERE "
                + " AND ".join(clauses)
                + " ORDER BY lower(r.folder), lower(r.title), r.id "
                "LIMIT %(limit)s",
                params,
            )
        ).fetchall()
    page = rows[:limit]
    next_cursor: str | None = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            master,
            _CATALOG_ENDPOINT,
            filters,
            (str(last[16]), str(last[17]), int(last[0])),
        )
    return UTF8JSONResponse(
        {"items": [_report_card(row) for row in page], "next_cursor": next_cursor}
    )


async def list_connection_choices(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("author", "admin"))],
) -> Response:
    limit, search, cursor_value = _choice_query(request)
    filters = {"search": search}
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    cursor_key: tuple[str, int] | None = None
    if cursor_value is not None:
        try:
            cursor_key = cursors.decode(master, _CHOICE_ENDPOINT, filters, cursor_value)
        except CursorInvalid:
            raise api_error(400) from None

    params: dict[str, object] = {
        "user_id": principal.user_id,
        "role": principal.role,
        "limit": limit + 1,
    }
    clauses = [
        "c.is_active",
        (
            "EXISTS (SELECT 1 FROM connection_acl a WHERE a.connection_id = c.id "
            "AND a.can_use AND (a.user_id = %(user_id)s OR a.role = %(role)s))"
        ),
    ]
    if search is not None:
        clauses.append("strpos(lower(c.name), lower(%(search)s)) > 0")
        params["search"] = search
    if cursor_key is not None:
        clauses.append("(lower(c.name), c.id) > (%(cursor_name)s, %(cursor_id)s)")
        params["cursor_name"], params["cursor_id"] = cursor_key
    async with assist_connection(request.app.state.assist_pool) as conn:
        rows = await (
            await conn.execute(
                "SELECT c.id, c.name, lower(c.name) FROM connection c WHERE "
                + " AND ".join(clauses)
                + " ORDER BY lower(c.name), c.id LIMIT %(limit)s",
                params,
            )
        ).fetchall()
    page = rows[:limit]
    next_cursor: str | None = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            master, _CHOICE_ENDPOINT, filters, (str(last[2]), int(last[0]))
        )
    return UTF8JSONResponse(
        {
            "items": [
                {"connection_id": str(row[0]), "name": str(row[1])} for row in page
            ],
            "next_cursor": next_cursor,
        }
    )


async def get_report(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("viewer", "author", "admin"))],
) -> Response:
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                _CARD_SELECT + " WHERE lower(r.slug) = lower(%(slug)s)",
                {
                    "slug": request.path_params["slug"],
                    "user_id": principal.user_id,
                    "role": principal.role,
                },
            )
        ).fetchone()
        if row is None:
            # A viewer learns nothing of a slug it may not open: unknown is the
            # refusal of unpublished and of no can_view, as on run. An author
            # learns that a slug is taken from create anyway.
            if principal.role == "viewer":
                raise access_denied()
            raise api_error(404)
        published = row[7] is not None
        allowed = published and bool(row[9])
        if principal.role != "viewer":
            allowed = allowed or bool(row[12])
        if not allowed:
            raise access_denied()

        revision: dict[str, object] | None = None
        if published:
            rev = await (
                await conn.execute(
                    "SELECT id, revision_no, visualization, chart_config, "
                    "sort_contract, budget, export_budget, export_allowed, "
                    "param_contract_hash, schema_fingerprint, sealed_at "
                    "FROM report_revision WHERE id = %s",
                    (row[7],),
                )
            ).fetchone()
            assert rev is not None
            parameters = await (
                await conn.execute(
                    "SELECT name, pg_type, ui_type, required, default_value, "
                    "allowed_values, sensitivity, position "
                    "FROM revision_parameter WHERE revision_id = %s "
                    "ORDER BY position",
                    (row[7],),
                )
            ).fetchall()
            columns = await (
                await conn.execute(
                    "SELECT name, pg_type, label, format, visible, sortable, "
                    "is_key, is_link_trigger, sensitivity, position "
                    "FROM revision_column WHERE revision_id = %s "
                    "ORDER BY position",
                    (row[7],),
                )
            ).fetchall()
            revision = {
                "revision_id": str(rev[0]),
                "revision_no": rev[1],
                "visualization": rev[2],
                "chart_config": rev[3],
                "sort_contract": rev[4],
                "budget": rev[5],
                "export_budget": rev[6],
                "export_allowed": rev[7],
                "param_contract_hash": rev[8],
                "schema_fingerprint": rev[9],
                "sealed_at": rfc3339(rev[10]),
                "parameters": [
                    dict(
                        zip(
                            (
                                "name",
                                "pg_type",
                                "ui_type",
                                "required",
                                "default_value",
                                "allowed_values",
                                "sensitivity",
                                "position",
                            ),
                            item,
                            strict=True,
                        )
                    )
                    for item in parameters
                ],
                "columns": [
                    dict(
                        zip(
                            (
                                "name",
                                "pg_type",
                                "label",
                                "format",
                                "visible",
                                "sortable",
                                "is_key",
                                "is_link_trigger",
                                "sensitivity",
                                "position",
                            ),
                            item,
                            strict=True,
                        )
                    )
                    for item in columns
                ],
            }
    return UTF8JSONResponse({"report": _report_card(row), "revision": revision})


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
        Op("GET", "/api/v1/reports", 200, (400, 401, 503), success_model=ReportPage),
        Op("POST", "/api/v1/reports", 201, (400, 401, 403, 404, 409, 503)),
        Op(
            "GET",
            "/api/v1/reports/{slug}",
            200,
            (401, 403, 404, 503),
            success_model=ReportView,
        ),
        Op("GET", "/api/v1/connections", 200, (400, 401, 403, 503)),
    ],
    handlers={
        ("GET", "/api/v1/reports"): list_reports,
        ("POST", "/api/v1/reports"): create_report,
        ("GET", "/api/v1/reports/{slug}"): get_report,
        ("GET", "/api/v1/connections"): list_connection_choices,
    },
)

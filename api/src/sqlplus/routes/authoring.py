"""Authoring endpoints (docs/API.md «Authoring»)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import AsyncIterator, Iterable, Mapping
from time import monotonic
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Request, Response
from psycopg import IntegrityError
from psycopg.types.json import Jsonb
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from sqlplus import cursors
from sqlplus.app import (
    ApiError,
    UTF8JSONResponse,
    access_denied,
    api_error,
    error_envelope,
    service_unavailable,
)
from sqlplus.clock import rfc3339
from sqlplus.connection_acl import require_connection_use
from sqlplus.cursors import CursorInvalid
from sqlplus.db import assist_connection
from sqlplus.execution import (
    AssistUnavailable,
    RunCreate,
    StreamError,
    TerminalOutcome,
    adapt_prepared,
    create_run_async,
    finish_run_async,
    normalize_sort,
    open_run_stream,
)
from sqlplus.execution.budget import InvalidRequest, resolve_budget
from sqlplus.execution.parameters import InvalidParameter, prepare_parameter_hash
from sqlplus.execution.target import BUILTIN_TYPES
from sqlplus.execution.watch import RunWatcher
from sqlplus.keys import decode_master_key
from sqlplus.presentation import (
    ChartConfig,
    ColumnFormat,
    Visualization,
    validate_presentation,
)
from sqlplus.report_access import sees_report
from sqlplus.report_diff import revision_diff
from sqlplus.report_drafts import editable_draft
from sqlplus.report_preview import PreviewAliasRejected, PreviewCapture
from sqlplus.report_publish import (
    PublishCompatibility,
    PublishRetry,
    publish_revision,
    retire_revision,
)
from sqlplus.report_rollback import rollback_draft
from sqlplus.report_seal import revision_detail, seal_draft
from sqlplus.routes.base import BIGINT_REGEX, Op, stub_router
from sqlplus.routes.run import (
    EXECUTION_ERRORS,
    _load_target_row,
    _parameter_error,
    _WatchedStreamingResponse,
)
from sqlplus.sessions import Principal, require_guard
from sqlplus.sqlcheck import SQLRejected, validate_sql
from sqlplus.strict_json import is_contract_text, read_strict_body

REPORT = "/api/v1/reports/{slug}"
_HASH = re.compile(r"[0-9a-f]{64}")
_HISTORY_ENDPOINT = "reports.history"
_ACL_PRINCIPALS_ENDPOINT = "reports.acl.principals"
_COLUMN_TYPES = frozenset(
    type_name + suffix
    for type_name, _ in BUILTIN_TYPES.values()
    for suffix in ("", "[]")
)


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Parameter(_Input):
    name: StrictStr
    pg_type: StrictStr
    ui_type: StrictStr
    required: StrictBool
    default_value: object | None
    allowed_values: list[object] | None
    sensitivity: StrictStr
    position: StrictInt = Field(ge=0, le=2_147_483_647)


class _Column(_Input):
    name: StrictStr
    pg_type: StrictStr
    label: StrictStr
    format: ColumnFormat | None
    visible: StrictBool
    sortable: StrictBool
    is_key: StrictBool
    is_link_trigger: StrictBool
    sensitivity: StrictStr
    position: StrictInt = Field(ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def valid_column(self) -> _Column:
        if (
            not 1 <= len(self.name.strip()) <= 128
            or self.pg_type not in _COLUMN_TYPES
            or not 1 <= len(self.label.strip()) <= 256
            or self.sensitivity not in {"none", "pii", "secret"}
            or (
                self.is_link_trigger
                and (not self.visible or self.sensitivity != "none")
            )
        ):
            raise ValueError("invalid column")
        return self


class _Sort(_Input):
    column: StrictStr
    direction: StrictStr
    nulls: StrictStr
    tie_breaker: StrictBool


class _Link(_Input):
    trigger_column: StrictStr
    target_report_id: StrictStr
    target_param_contract_hash: StrictStr
    mapping: dict[str, StrictStr]
    label: StrictStr
    mode: StrictStr

    @model_validator(mode="after")
    def valid_link(self) -> _Link:
        if (
            re.fullmatch(f"(?:{BIGINT_REGEX})", self.target_report_id) is None
            or _HASH.fullmatch(self.target_param_contract_hash) is None
            or not self.mapping
            or not 1 <= len(self.label.strip()) <= 256
            or self.mode != "navigate"
            or any(
                re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name) is None
                or name.startswith("__sqlplus_")
                for name in self.mapping
            )
        ):
            raise ValueError("invalid link")
        return self


class PutDraftRequest(_Input):
    version: StrictInt = Field(ge=1, le=2_147_483_646)
    sql_text: StrictStr
    visualization: Visualization
    chart_config: ChartConfig | None
    sort_contract: list[_Sort] | None
    budget: dict[str, StrictInt]
    export_budget: dict[str, StrictInt]
    export_allowed: StrictBool
    parameters: list[_Parameter]
    columns: list[_Column]
    links: list[_Link]

    @field_validator("sql_text")
    @classmethod
    def normalize_sql(cls, value: str) -> str:
        return unicodedata.normalize(
            "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
        )

    @model_validator(mode="after")
    def valid_children(self) -> PutDraftRequest:
        validate_presentation(
            self.visualization,
            None if self.chart_config is None else self.chart_config.model_dump(),
            [item.model_dump() for item in self.columns],
        )
        if len(self.parameters) > 100:
            raise ValueError("too many parameters")
        if (
            len({item.name for item in self.parameters}) != len(self.parameters)
            or len({item.position for item in self.parameters}) != len(self.parameters)
            or len({item.name for item in self.columns}) != len(self.columns)
            or len({item.position for item in self.columns}) != len(self.columns)
        ):
            raise ValueError("duplicate draft child")
        try:
            prepare_parameter_hash({}, [item.model_dump() for item in self.parameters])
        except InvalidParameter:
            raise ValueError("invalid parameter specification") from None
        columns = {item.name: item for item in self.columns}
        if self.sort_contract is not None:
            if len({item.column for item in self.sort_contract}) != len(
                self.sort_contract
            ):
                raise ValueError("duplicate sort column")
            for item in self.sort_contract:
                column = columns.get(item.column)
                if (
                    column is None
                    or not column.sortable
                    or (item.tie_breaker and not column.is_key)
                    or item.direction not in {"asc", "desc"}
                    or item.nulls not in {"first", "last"}
                ):
                    raise ValueError("invalid sort contract")
        for item in self.links:
            trigger = columns.get(item.trigger_column)
            if (
                trigger is None
                or not trigger.visible
                or not trigger.is_link_trigger
                or trigger.sensitivity != "none"
                or any(
                    source not in columns
                    or not columns[source].visible
                    or columns[source].sensitivity != "none"
                    for source in item.mapping.values()
                )
            ):
                raise ValueError("invalid link source")
        if len(
            {
                (item.trigger_column, item.target_report_id, item.label)
                for item in self.links
            }
        ) != len(self.links):
            raise ValueError("duplicate link")
        return self


class PreviewRequest(_Input):
    version: StrictInt = Field(ge=1, le=2_147_483_646)
    parameters: dict[str, object]


class SealRequest(_Input):
    version: StrictInt = Field(ge=1, le=2_147_483_646)
    note: StrictStr | None = None


class PublishRequest(_Input):
    revision_id: StrictStr
    note: StrictStr | None = None


class RetireRequest(_Input):
    revision_id: StrictStr
    note: StrictStr | None = None


class RollbackRequest(_Input):
    version: StrictInt = Field(ge=1, le=2_147_483_646)
    revision_id: StrictStr


class ReportAclEntry(_Input):
    role: Literal["admin", "author", "viewer"] | None
    user_id: StrictStr | None
    can_view: StrictBool
    can_view_pii: StrictBool
    can_export: StrictBool
    can_edit: StrictBool
    can_publish: StrictBool
    can_manage_acl: StrictBool

    @field_validator("user_id")
    @classmethod
    def valid_user_id(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(f"(?:{BIGINT_REGEX})", value) is None:
            raise ValueError("invalid ACL user id")
        return value

    @model_validator(mode="after")
    def one_principal(self) -> ReportAclEntry:
        if (self.role is None) == (self.user_id is None):
            raise ValueError("ACL entry needs exactly one principal")
        return self


class PutReportAclRequest(_Input):
    entries: list[ReportAclEntry]
    expected_entries: list[ReportAclEntry] | None = None

    @field_validator("expected_entries", mode="before")
    @classmethod
    def non_null_expected_entries(cls, value: object) -> object:
        if value is None:
            raise ValueError("expected ACL entries must be a list")
        return value

    @model_validator(mode="after")
    def unique_principals(self) -> PutReportAclRequest:
        for entries in (self.entries, self.expected_entries):
            if entries is None:
                continue
            principals = [
                ("role", entry.role)
                if entry.role is not None
                else ("user_id", entry.user_id)
                for entry in entries
            ]
            if len(principals) != len(set(principals)):
                raise ValueError("duplicate ACL principal")
        return self


_ACL_RIGHTS = (
    "can_view",
    "can_view_pii",
    "can_export",
    "can_edit",
    "can_publish",
    "can_manage_acl",
)


def _acl_signature(
    entries: Iterable[Mapping[str, object]],
) -> dict[tuple[str, object], tuple[object, ...]]:
    return {
        ("role", entry["role"])
        if entry["role"] is not None
        else ("user_id", int(str(entry["user_id"]))): tuple(
            entry[right] for right in _ACL_RIGHTS
        )
        for entry in entries
    }


async def _draft_stage(request: Request, principal: Principal) -> None:
    async with assist_connection(request.app.state.assist_pool) as conn:
        request.state.editable_draft = await editable_draft(
            conn, request.path_params["slug"], principal
        )


_DRAFT_GUARD = require_guard("author", "admin", stages=(_draft_stage,))
_SAVE_GUARD = require_connection_use(
    lambda request: int(request.state.editable_draft["connection_id"]),
    "author",
    "admin",
    resource_stages=(_draft_stage,),
)


async def _publish_stage(request: Request, principal: Principal) -> None:
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                "SELECT r.id, r.connection_id, EXISTS ("
                "SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
                "AND a.can_publish AND (a.user_id = %(user_id)s "
                "OR a.role = %(role)s)) FROM report r "
                "WHERE lower(r.slug) = lower(%(slug)s)",
                {
                    "slug": request.path_params["slug"],
                    "user_id": principal.user_id,
                    "role": principal.role,
                },
            )
        ).fetchone()
    if row is None:
        raise api_error(404)
    if not row[2]:
        raise access_denied()
    request.state.publish_report_id = int(row[0])
    request.state.publish_connection_id = int(row[1])


_PUBLISH_GUARD = require_connection_use(
    lambda request: request.state.publish_connection_id,
    "author",
    "admin",
    resource_stages=(_publish_stage,),
)


async def _report_acl_entries(conn: Any, report_id: int) -> list[dict[str, object]]:
    rows = await (
        await conn.execute(
            "SELECT role, user_id, can_view, can_view_pii, can_export, "
            "can_edit, can_publish, can_manage_acl FROM report_acl "
            "WHERE report_id = %s ORDER BY (role IS NULL), "
            "CASE role WHEN 'admin' THEN 0 WHEN 'author' THEN 1 "
            "WHEN 'viewer' THEN 2 ELSE 3 END, user_id",
            (report_id,),
        )
    ).fetchall()
    return [
        {
            "role": entry[0],
            "user_id": None if entry[1] is None else str(entry[1]),
            "can_view": entry[2],
            "can_view_pii": entry[3],
            "can_export": entry[4],
            "can_edit": entry[5],
            "can_publish": entry[6],
            "can_manage_acl": entry[7],
        }
        for entry in rows
    ]


async def _acl_stage(request: Request, principal: Principal) -> None:
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                "SELECT r.id, EXISTS (SELECT 1 FROM report_acl a "
                "WHERE a.report_id = r.id AND a.can_manage_acl "
                "AND (a.user_id = %(user_id)s OR a.role = %(role)s)) "
                "FROM report r WHERE lower(r.slug) = lower(%(slug)s)",
                {
                    "slug": request.path_params["slug"],
                    "user_id": principal.user_id,
                    "role": principal.role,
                },
            )
        ).fetchone()
        if row is None:
            raise api_error(404)
        if not row[1]:
            raise access_denied()
        entries = await _report_acl_entries(conn, int(row[0]))
    request.state.report_acl = {
        "report_id": str(row[0]),
        "entries": entries,
    }


_ACL_GUARD = require_guard("author", "admin", stages=(_acl_stage,))


async def get_report_acl(
    request: Request,
    principal: Annotated[Principal, Depends(_ACL_GUARD)],
) -> Response:
    del principal
    return UTF8JSONResponse(request.state.report_acl)


async def get_acl_principals(
    request: Request,
    principal: Annotated[Principal, Depends(_ACL_GUARD)],
) -> Response:
    del principal
    allowed = {"search", "cursor", "limit"}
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
    cursor_value = values["cursor"]
    if cursor_value is not None and not cursor_value:
        raise api_error(400)

    report_id = int(request.state.report_acl["report_id"])
    filters = {"report_id": report_id, "search": search}
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    cursor_key: tuple[str, int] | None = None
    if cursor_value is not None:
        try:
            cursor_key = cursors.decode(
                master, _ACL_PRINCIPALS_ENDPOINT, filters, cursor_value
            )
        except CursorInvalid:
            raise api_error(400) from None

    clauses = ["u.is_active"]
    params: dict[str, object] = {"limit": limit + 1}
    if search is not None:
        clauses.append(
            "(strpos(lower(u.login), lower(%(search)s)) > 0 OR "
            "strpos(lower(u.display_name), lower(%(search)s)) > 0)"
        )
        params["search"] = search
    if cursor_key is not None:
        clauses.append("(lower(u.login), u.id) > (%(cursor_login)s, %(cursor_id)s)")
        params["cursor_login"], params["cursor_id"] = cursor_key
    async with assist_connection(request.app.state.assist_pool) as conn:
        rows = await (
            await conn.execute(
                "SELECT u.id, u.login, u.display_name, u.role, lower(u.login) "
                "FROM app_user u WHERE "
                + " AND ".join(clauses)
                + " ORDER BY lower(u.login), u.id LIMIT %(limit)s",
                params,
            )
        ).fetchall()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            master, _ACL_PRINCIPALS_ENDPOINT, filters, (str(last[4]), int(last[0]))
        )
    return UTF8JSONResponse(
        {
            "items": [
                {
                    "user_id": str(row[0]),
                    "login": row[1],
                    "display_name": row[2],
                    "role": row[3],
                }
                for row in page
            ],
            "next_cursor": next_cursor,
        }
    )


async def put_report_acl(
    request: Request,
    principal: Annotated[Principal, Depends(_ACL_GUARD)],
) -> Response:
    body = await read_strict_body(request, PutReportAclRequest)
    report_id = int(request.state.report_acl["report_id"])
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        locked = await (
            await conn.execute(
                "SELECT id FROM report WHERE id = %s FOR UPDATE", (report_id,)
            )
        ).fetchone()
        if locked is None:
            raise api_error(404)
        allowed = await (
            await conn.execute(
                "SELECT 1 FROM report_acl WHERE report_id = %s "
                "AND can_manage_acl AND (user_id = %s OR role = %s)",
                (report_id, principal.user_id, principal.role),
            )
        ).fetchone()
        if allowed is None:
            raise access_denied()
        if body.expected_entries is not None:
            stored = await _report_acl_entries(conn, report_id)
            expected = [entry.model_dump() for entry in body.expected_entries]
            if _acl_signature(expected) != _acl_signature(stored):
                raise ApiError(409, "conflict", "Конфликт", "acl.changed")
        user_ids = {int(entry.user_id) for entry in body.entries if entry.user_id}
        if user_ids:
            users = await (
                await conn.execute(
                    "SELECT id FROM app_user WHERE id = ANY(%s) FOR SHARE",
                    (list(user_ids),),
                )
            ).fetchall()
            if {int(row[0]) for row in users} != user_ids:
                raise api_error(400)
        await conn.execute("DELETE FROM report_acl WHERE report_id = %s", (report_id,))
        for entry in body.entries:
            await conn.execute(
                "INSERT INTO report_acl (report_id, role, user_id, can_view, "
                "can_view_pii, can_export, can_edit, can_publish, can_manage_acl) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    report_id,
                    entry.role,
                    None if entry.user_id is None else int(entry.user_id),
                    entry.can_view,
                    entry.can_view_pii,
                    entry.can_export,
                    entry.can_edit,
                    entry.can_publish,
                    entry.can_manage_acl,
                ),
            )
        manager = await (
            await conn.execute(
                "SELECT 1 FROM report_acl a JOIN app_user u ON u.is_active "
                "AND u.role IN ('author', 'admin') "
                "AND (a.user_id = u.id OR a.role = u.role) "
                "WHERE a.report_id = %s AND a.can_manage_acl LIMIT 1",
                (report_id,),
            )
        ).fetchone()
        if manager is None:
            raise ApiError(409, "conflict", "Конфликт", "resource.conflict")
        entries = await _report_acl_entries(conn, report_id)
    return UTF8JSONResponse({"report_id": str(report_id), "entries": entries})


async def get_draft(
    request: Request,
    principal: Annotated[Principal, Depends(_DRAFT_GUARD)],
) -> Response:
    del principal
    return UTF8JSONResponse(request.state.editable_draft)


async def put_draft(
    request: Request,
    principal: Annotated[Principal, Depends(_SAVE_GUARD)],
) -> Response:
    body = await read_strict_body(request, PutDraftRequest)
    report_id = int(request.state.editable_draft["report_id"])
    connection_id = int(request.state.editable_draft["connection_id"])
    params = {
        "report_id": report_id,
        "connection_id": connection_id,
        "user_id": principal.user_id,
        "role": principal.role,
        "version": body.version,
        "sql_text": body.sql_text,
        "visualization": body.visualization,
        "chart_config": (
            None if body.chart_config is None else Jsonb(body.chart_config.model_dump())
        ),
        "sort_contract": (
            None
            if body.sort_contract is None
            else Jsonb([item.model_dump() for item in body.sort_contract])
        ),
        "budget": Jsonb(body.budget),
        "export_budget": Jsonb(body.export_budget),
        "export_allowed": body.export_allowed,
    }
    try:
        async with (
            assist_connection(request.app.state.assist_pool) as conn,
            conn.transaction(),
        ):
            allowed = await (
                await conn.execute(
                    "SELECT c.default_budget FROM report r "
                    "JOIN connection c ON c.id = r.connection_id "
                    "JOIN report_acl a ON a.report_id = r.id AND a.can_edit "
                    "AND (a.user_id = %(user_id)s OR a.role = %(role)s) "
                    "JOIN connection_acl ca ON ca.connection_id = c.id "
                    "AND ca.can_use AND (ca.user_id = %(user_id)s "
                    "OR ca.role = %(role)s) "
                    "WHERE r.id = %(report_id)s "
                    "AND c.id = %(connection_id)s AND c.is_active "
                    "FOR SHARE OF r, c, a, ca",
                    params,
                )
            ).fetchone()
            if allowed is None:
                raise access_denied()
            resolve_budget(
                "view", connection_budget=allowed[0], revision_budget=body.budget
            )
            resolve_budget(
                "export",
                connection_budget=allowed[0],
                revision_budget=body.export_budget,
            )
            changed = await (
                await conn.execute(
                    "UPDATE report_draft d SET version = d.version + 1, "
                    "sql_text = %(sql_text)s, visualization = %(visualization)s, "
                    "chart_config = %(chart_config)s, "
                    "sort_contract = %(sort_contract)s, budget = %(budget)s, "
                    "export_budget = %(export_budget)s, "
                    "export_allowed = %(export_allowed)s, "
                    "updated_by = %(user_id)s, updated_at = clock_timestamp(), "
                    "last_preview_at = CASE WHEN d.sql_text IS DISTINCT FROM "
                    "%(sql_text)s THEN NULL ELSE d.last_preview_at END, "
                    "schema_fingerprint = CASE WHEN d.sql_text IS DISTINCT FROM "
                    "%(sql_text)s THEN NULL ELSE d.schema_fingerprint END "
                    "WHERE d.report_id = %(report_id)s AND d.version = %(version)s "
                    "RETURNING d.version",
                    params,
                )
            ).fetchone()
            if changed is None:
                raise ApiError(409, "conflict", "Конфликт", "resource.conflict")
            old = await editable_draft(conn, request.path_params["slug"], principal)
            new_parameters = [item.model_dump() for item in body.parameters]
            old_shape = [
                (item["name"], item["pg_type"], item["position"], item["visible"])
                for item in old["columns"]
            ]
            new_shape = [
                (item.name, item.pg_type, item.position, item.visible)
                for item in body.columns
            ]
            if old["parameters"] != new_parameters or old_shape != new_shape:
                await conn.execute(
                    "UPDATE report_draft SET last_preview_at = NULL, "
                    "schema_fingerprint = NULL WHERE report_id = %s",
                    (report_id,),
                )
            # A new link target is one the editor sees; an unknown id gets the
            # same 400. A target already saved in the draft stays, so a lost
            # right does not block every save.
            added = sorted(
                {int(item.target_report_id) for item in body.links}
                - {int(item["target_report_id"]) for item in old["links"]}
            )
            if added:
                seen = await (
                    await conn.execute(
                        "SELECT count(*) FROM report r WHERE r.id = ANY(%(ids)s) "
                        "AND " + sees_report("r"),
                        {
                            "ids": added,
                            "user_id": principal.user_id,
                            "role": principal.role,
                        },
                    )
                ).fetchone()
                if seen is None or seen[0] != len(added):
                    raise api_error(400)
            await conn.execute(
                "DELETE FROM draft_link WHERE draft_id = %s", (report_id,)
            )
            await conn.execute(
                "DELETE FROM draft_parameter WHERE draft_id = %s", (report_id,)
            )
            await conn.execute(
                "DELETE FROM draft_column WHERE draft_id = %s", (report_id,)
            )
            for item in body.parameters:
                await conn.execute(
                    "INSERT INTO draft_parameter (draft_id, name, pg_type, "
                    "ui_type, required, default_value, allowed_values, "
                    "sensitivity, position) VALUES (%s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s)",
                    (
                        report_id,
                        item.name,
                        item.pg_type,
                        item.ui_type,
                        item.required,
                        None
                        if item.default_value is None
                        else Jsonb(item.default_value),
                        None
                        if item.allowed_values is None
                        else Jsonb(item.allowed_values),
                        item.sensitivity,
                        item.position,
                    ),
                )
            for item in body.columns:
                await conn.execute(
                    "INSERT INTO draft_column (draft_id, name, pg_type, label, "
                    "format, visible, sortable, is_key, is_link_trigger, "
                    "sensitivity, position) VALUES (%s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s, %s)",
                    (
                        report_id,
                        item.name,
                        item.pg_type,
                        item.label,
                        None
                        if item.format is None
                        else Jsonb(item.format.model_dump()),
                        item.visible,
                        item.sortable,
                        item.is_key,
                        item.is_link_trigger,
                        item.sensitivity,
                        item.position,
                    ),
                )
            for item in body.links:
                await conn.execute(
                    "INSERT INTO draft_link (draft_id, trigger_column, "
                    "target_report_id, target_param_contract_hash, mapping, "
                    "label, mode) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (
                        report_id,
                        item.trigger_column,
                        int(item.target_report_id),
                        item.target_param_contract_hash,
                        Jsonb(item.mapping),
                        item.label,
                        item.mode,
                    ),
                )
            saved = await editable_draft(conn, request.path_params["slug"], principal)
    except InvalidRequest:
        raise api_error(400) from None
    except IntegrityError:
        raise api_error(400) from None
    return UTF8JSONResponse(saved)


async def preview_report(
    request: Request,
    principal: Annotated[Principal, Depends(_SAVE_GUARD)],
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, PreviewRequest)
    draft = request.state.editable_draft
    connection_id = int(draft["connection_id"])
    async with assist_connection(request.app.state.assist_pool) as conn:
        connection = await (
            await conn.execute(
                "SELECT c.default_budget, c.max_concurrency, EXISTS ("
                "SELECT 1 FROM report_acl a WHERE a.report_id = %s "
                "AND a.can_view_pii AND (a.user_id = %s OR a.role = %s)) "
                "FROM connection c WHERE c.id = %s AND c.is_active",
                (
                    int(draft["report_id"]),
                    principal.user_id,
                    principal.role,
                    connection_id,
                ),
            )
        ).fetchone()
    if connection is None:
        raise access_denied()
    try:
        budget = resolve_budget(
            "preview",
            connection_budget=connection[0],
            revision_budget=draft["budget"],
            connection_max_concurrency=connection[1],
        )
    except InvalidRequest:
        raise api_error(400) from None
    try:
        tokenized = validate_sql(
            draft["sql_text"],
            {item["name"]: item["pg_type"] for item in draft["parameters"]},
        )
    except SQLRejected as error:
        return error_envelope(
            request,
            status_code=422,
            error_class="sql_rejected",
            message="SQL отклонён",
            details=error.details.as_dict(),
        )
    try:
        prepared = prepare_parameter_hash(body.parameters, draft["parameters"])
        normalized_sort = normalize_sort(
            [], draft["columns"], draft["sort_contract"] or []
        )
    except InvalidParameter as error:
        return _parameter_error(request, error)
    supervisor = request.app.state.run_supervisor
    if not await supervisor.reserve():
        raise service_unavailable()
    reserved = True
    try:
        try:
            async with assist_connection(request.app.state.assist_pool) as conn:
                run = await create_run_async(
                    conn,
                    RunCreate(
                        user_id=principal.user_id,
                        kind="preview",
                        revision_id=None,
                        draft_id=int(draft["report_id"]),
                        connection_id=connection_id,
                        params_hash=prepared.params_hash,
                        budget=budget,
                        sql_text=draft["sql_text"],
                        trace_id=UUID(request.state.trace_id),
                    ),
                    recovery_connection=lambda: assist_connection(
                        request.app.state.assist_pool
                    ),
                )
        except AssistUnavailable:
            raise service_unavailable() from None
        committed_monotonic = monotonic()
        watcher = RunWatcher(
            supervisor=supervisor,
            run=run,
            committed_monotonic=committed_monotonic,
            admission=request.app.state.admission,
            assist_pool=request.app.state.assist_pool,
            receive=request.receive,
        )
        accepting = await supervisor.register(watcher)
        reserved = False
    finally:
        if reserved:
            await supervisor.release_reservation()
    if not accepting:
        await watcher.reject_shutdown()
        raise service_unavailable()
    try:
        bound_values = adapt_prepared(prepared, draft["parameters"])
    except InvalidParameter as error:
        async with assist_connection(request.app.state.assist_pool) as conn:
            await finish_run_async(
                conn, run.trace_id, TerminalOutcome("failed", None, "invalid_parameter")
            )
        await watcher.close()
        return _parameter_error(request, error)

    async def load_row() -> dict[str, object] | None:
        return await _load_target_row(request, connection_id)

    capture = PreviewCapture(
        draft,
        expected_version=body.version,
        user_id=principal.user_id,
        assist_pool=request.app.state.assist_pool,
    )
    try:
        stream = await open_run_stream(
            run=run,
            committed_monotonic=committed_monotonic,
            user_id=principal.user_id,
            connection_id=connection_id,
            registry=request.app.state.target_pools,
            load_row=load_row,
            admission=request.app.state.admission,
            assist_pool=request.app.state.assist_pool,
            bind_sql=tokenized.bind_sql,
            bound_values=bound_values,
            expected_fingerprint=None,
            output_columns=[],
            normalized_sort=normalized_sort,
            budget=budget,
            can_view_pii=bool(connection[2]),
            watcher=watcher,
            preview_handler=capture,
        )
    except StreamError as error:
        await watcher.close()
        details = {"message_key": error.message_key, "retryable": error.retryable}
        if error.error_class == "sql_rejected":
            details["position"] = None
        if isinstance(error, PreviewAliasRejected):
            details["column_name"] = error.column_name
        return error_envelope(
            request,
            status_code=error.http_status,
            error_class=error.error_class,
            message="Ошибка выполнения отчёта",
            details=details,
        )
    except BaseException:
        await watcher.close()
        raise

    async def records() -> AsyncIterator[bytes]:
        watcher.bind_operation()
        async with stream:
            async for record in stream:
                yield record

    return _WatchedStreamingResponse(records(), watcher, stream)


async def seal_report(
    request: Request,
    principal: Annotated[Principal, Depends(_SAVE_GUARD)],
) -> Response:
    if request.query_params:
        raise api_error(400)
    key = request.headers.get("idempotency-key")
    if key is None or not key.isascii() or not 1 <= len(key) <= 256:
        raise api_error(400)
    body = await read_strict_body(request, SealRequest)
    try:
        async with (
            assist_connection(request.app.state.assist_pool) as conn,
            conn.transaction(),
        ):
            revision = await seal_draft(
                conn,
                request.path_params["slug"],
                principal,
                int(request.state.editable_draft["report_id"]),
                body.version,
                key,
                body.note,
            )
    except SQLRejected as error:
        return error_envelope(
            request,
            status_code=422,
            error_class="sql_rejected",
            message="SQL отклонён",
            details=error.details.as_dict(),
        )
    return UTF8JSONResponse(revision, status_code=201)


async def publish_report(
    request: Request,
    principal: Annotated[Principal, Depends(_PUBLISH_GUARD)],
) -> Response:
    if request.query_params:
        raise api_error(400)
    key = request.headers.get("idempotency-key")
    if key is None or not key.isascii() or not 1 <= len(key) <= 256:
        raise api_error(400)
    body = await read_strict_body(request, PublishRequest)
    if re.fullmatch(f"(?:{BIGINT_REGEX})", body.revision_id) is None:
        raise api_error(400)
    for _ in range(3):
        try:
            async with (
                assist_connection(request.app.state.assist_pool) as conn,
                conn.transaction(),
            ):
                result = await publish_revision(
                    conn,
                    request.path_params["slug"],
                    principal,
                    request.state.publish_report_id,
                    int(body.revision_id),
                    key,
                    body.note,
                )
        except PublishRetry:
            continue
        except PublishCompatibility as conflict:
            return error_envelope(
                request,
                status_code=409,
                error_class="conflict",
                message="Конфликт",
                details={
                    "message_key": "publication.incompatible_contract",
                    "links": conflict.links,
                },
            )
        return UTF8JSONResponse(result)
    raise ApiError(409, "conflict", "Конфликт", "resource.conflict")


async def retire_report(
    request: Request,
    principal: Annotated[Principal, Depends(_PUBLISH_GUARD)],
) -> Response:
    if request.query_params:
        raise api_error(400)
    key = request.headers.get("idempotency-key")
    if key is None or not key.isascii() or not 1 <= len(key) <= 256:
        raise api_error(400)
    body = await read_strict_body(request, RetireRequest)
    if re.fullmatch(f"(?:{BIGINT_REGEX})", body.revision_id) is None:
        raise api_error(400)
    for _ in range(3):
        try:
            async with (
                assist_connection(request.app.state.assist_pool) as conn,
                conn.transaction(),
            ):
                result = await retire_revision(
                    conn,
                    request.path_params["slug"],
                    principal,
                    request.state.publish_report_id,
                    int(body.revision_id),
                    key,
                    body.note,
                )
        except PublishRetry:
            continue
        return UTF8JSONResponse(result)
    raise ApiError(409, "conflict", "Конфликт", "resource.conflict")


async def get_history(
    request: Request,
    principal: Annotated[Principal, Depends(_DRAFT_GUARD)],
) -> Response:
    del principal
    if any(key not in {"limit", "cursor"} for key in request.query_params):
        raise api_error(400)
    if any(len(request.query_params.getlist(key)) > 1 for key in ("limit", "cursor")):
        raise api_error(400)
    limit_raw = request.query_params.get("limit")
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

    report_id = int(request.state.editable_draft["report_id"])
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    filters: dict[str, object] = {"report_id": report_id}
    cursor_value = request.query_params.get("cursor")
    cursor_revision: int | None = None
    if cursor_value is not None:
        try:
            cursor_key = cursors.decode(
                master, _HISTORY_ENDPOINT, filters, cursor_value, key_parts=2
            )
        except CursorInvalid:
            raise api_error(400) from None
        if cursor_key[0] != str(report_id) or cursor_key[-1] > 2_147_483_647:
            raise api_error(400)
        cursor_revision = cursor_key[-1]

    params: dict[str, object] = {"report_id": report_id, "limit": limit + 1}
    after = ""
    if cursor_revision is not None:
        after = " AND revision_no < %(cursor_revision)s"
        params["cursor_revision"] = cursor_revision
    async with assist_connection(request.app.state.assist_pool) as conn:
        rows = await (
            await conn.execute(
                "SELECT id, revision_no, sql_hash, param_contract_hash, "
                "schema_fingerprint, sealed_by, sealed_at, note "
                "FROM report_revision WHERE report_id = %(report_id)s"
                + after
                + " ORDER BY revision_no DESC LIMIT %(limit)s",
                params,
            )
        ).fetchall()
        page = rows[:limit]
        events: dict[int, list[dict[str, object]]] = {int(row[0]): [] for row in page}
        if page:
            event_rows = await (
                await conn.execute(
                    "SELECT revision_id, id, action, actor_id, at, note "
                    "FROM publication_event WHERE report_id = %s "
                    "AND revision_id = ANY(%s::bigint[]) ORDER BY id",
                    (report_id, list(events)),
                )
            ).fetchall()
            for revision_id, event_id, action, actor_id, at, note in event_rows:
                events[int(revision_id)].append(
                    {
                        "event_id": str(event_id),
                        "action": action,
                        "actor_id": str(actor_id),
                        "at": rfc3339(at),
                        "note": note,
                    }
                )
    next_cursor = None
    if len(rows) > limit:
        next_cursor = cursors.encode(
            master, _HISTORY_ENDPOINT, filters, (str(report_id), int(page[-1][1]))
        )
    return UTF8JSONResponse(
        {
            "items": [
                {
                    "revision": {
                        "revision_id": str(row[0]),
                        "revision_no": row[1],
                        "sql_hash": row[2],
                        "param_contract_hash": row[3],
                        "schema_fingerprint": row[4],
                        "sealed_by": str(row[5]),
                        "sealed_at": rfc3339(row[6]),
                        "note": row[7],
                    },
                    "publication_events": events[int(row[0])],
                }
                for row in page
            ],
            "next_cursor": next_cursor,
        }
    )


async def get_revision(
    request: Request,
    principal: Annotated[Principal, Depends(_DRAFT_GUARD)],
) -> Response:
    del principal
    revision_id = int(request.path_params["revision_id"])
    report_id = int(request.state.editable_draft["report_id"])
    async with assist_connection(request.app.state.assist_pool) as conn:
        belongs = await (
            await conn.execute(
                "SELECT 1 FROM report_revision WHERE id = %s AND report_id = %s",
                (revision_id, report_id),
            )
        ).fetchone()
        if belongs is None:
            raise api_error(404)
        detail = await revision_detail(conn, revision_id)
    return UTF8JSONResponse(detail)


async def get_revision_diff(
    request: Request,
    principal: Annotated[Principal, Depends(_DRAFT_GUARD)],
) -> Response:
    del principal
    if any(key != "against_revision_id" for key in request.query_params):
        raise api_error(400)
    against_values = request.query_params.getlist("against_revision_id")
    if len(against_values) > 1 or (
        against_values
        and re.fullmatch(f"(?:{BIGINT_REGEX})", against_values[0]) is None
    ):
        raise api_error(400)

    revision_id = int(request.path_params["revision_id"])
    report_id = int(request.state.editable_draft["report_id"])
    async with assist_connection(request.app.state.assist_pool) as conn:
        target = await (
            await conn.execute(
                "SELECT revision_no FROM report_revision WHERE id = %s "
                "AND report_id = %s",
                (revision_id, report_id),
            )
        ).fetchone()
        if target is None:
            raise api_error(404)
        if against_values:
            source = await (
                await conn.execute(
                    "SELECT id FROM report_revision WHERE id = %s AND report_id = %s",
                    (int(against_values[0]), report_id),
                )
            ).fetchone()
        else:
            source = await (
                await conn.execute(
                    "SELECT id FROM report_revision WHERE report_id = %s "
                    "AND revision_no < %s ORDER BY revision_no DESC LIMIT 1",
                    (report_id, target[0]),
                )
            ).fetchone()
        if source is None:
            raise api_error(404)
        before = await revision_detail(conn, int(source[0]))
        after = await revision_detail(conn, revision_id)
    return UTF8JSONResponse(revision_diff(before, after))


async def rollback_report(
    request: Request,
    principal: Annotated[Principal, Depends(_SAVE_GUARD)],
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, RollbackRequest)
    if re.fullmatch(f"(?:{BIGINT_REGEX})", body.revision_id) is None:
        raise api_error(400)
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        draft = await rollback_draft(
            conn,
            request.path_params["slug"],
            principal,
            int(request.state.editable_draft["report_id"]),
            body.version,
            int(body.revision_id),
        )
    return UTF8JSONResponse(draft)


router = stub_router(
    "authoring",
    [
        Op("GET", f"{REPORT}/draft", 200, (401, 403, 404, 503)),
        Op(
            "PUT",
            f"{REPORT}/draft",
            200,
            (400, 401, 403, 404, 409, 503),
            request_model=PutDraftRequest,
        ),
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
    handlers={
        ("GET", f"{REPORT}/draft"): get_draft,
        ("PUT", f"{REPORT}/draft"): put_draft,
        ("POST", f"{REPORT}/preview"): preview_report,
        ("POST", f"{REPORT}/seal"): seal_report,
        ("POST", f"{REPORT}/publish"): publish_report,
        ("POST", f"{REPORT}/retire"): retire_report,
        ("GET", f"{REPORT}/acl"): get_report_acl,
        ("GET", f"{REPORT}/acl/principals"): get_acl_principals,
        ("PUT", f"{REPORT}/acl"): put_report_acl,
        ("GET", f"{REPORT}/history"): get_history,
        ("GET", f"{REPORT}/revisions/{{revision_id}}"): get_revision,
        ("GET", f"{REPORT}/revisions/{{revision_id}}/diff"): get_revision_diff,
        ("POST", f"{REPORT}/rollback"): rollback_report,
    },
)

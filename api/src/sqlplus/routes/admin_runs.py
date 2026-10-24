"""Read-only admin run journal (API.md Run journal, shared D11 cursors)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal, get_args
from uuid import UUID

from fastapi import Depends, Request, Response
from pydantic import BaseModel

from sqlplus import cursors
from sqlplus.app import UTF8JSONResponse, api_error, service_unavailable
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.routes.base import BIGINT_REGEX, TRACE_ID_REGEX
from sqlplus.sessions import Principal, require_role

RunState = Literal["running", "succeeded", "failed", "cancelled", "aborted"]
Completeness = Literal["complete", "complete_empty", "truncated"]
RunError = Literal[
    "invalid_parameter",
    "denied",
    "sql_rejected",
    "timeout",
    "byte_cap",
    "queue_timeout",
    "schema_drift",
    "draft_conflict",
    "connection",
    "driver",
    "cancelled",
    "deadline_reaper",
]


class AdminRun(BaseModel):
    trace_id: UUID
    user_id: str
    revision_id: str | None
    draft_id: str | None
    connection_id: str | None
    kind: Literal["view", "preview", "drill", "export", "ext"]
    status: RunState
    completeness: Completeness | None
    started_at: datetime
    deadline_at: datetime
    finished_at: datetime | None
    row_count: int
    byte_count: int
    duration_ms: int | None
    error_class: RunError | None
    sql_hash: str | None
    schema_fingerprint_seen: str | None
    user_login: str | None
    report_id: str | None
    report_slug: str | None
    connection_name: str | None


class AdminRunPage(BaseModel):
    items: list[AdminRun]
    next_cursor: str | None


_ENDPOINT = "admin.runs"
_IDENTIFIERS = ("user_id", "report_id", "connection_id")
_TIMES = ("started_from", "started_to")
_ENUMS = {
    "status": get_args(RunState),
    "error_class": get_args(RunError),
    "completeness": get_args(Completeness),
}
_FILTERS = (*_IDENTIFIERS, *_ENUMS, "trace_id", *_TIMES)
_COLUMNS = (
    "trace_id",
    "user_id",
    "revision_id",
    "draft_id",
    "connection_id",
    "kind",
    "status",
    "completeness",
    "started_at",
    "deadline_at",
    "finished_at",
    "row_count",
    "byte_count",
    "duration_ms",
    "error_class",
    "sql_hash",
    "schema_fingerprint_seen",
)
_NAMES = ("user_login", "report_id", "report_slug", "connection_name")
_SELECT = ", ".join(f"run.{column}" for column in _COLUMNS)
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z"
)


def _timestamp(value: str) -> datetime:
    if not _TIMESTAMP.fullmatch(value):
        raise ValueError("invalid timestamp")
    return datetime.fromisoformat(value)


def _query(request: Request) -> tuple[dict[str, str | None], int, str | None]:
    query = request.query_params
    if any(
        key not in {*_FILTERS, "limit", "cursor"} or len(query.getlist(key)) != 1
        for key in query
    ):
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
    filters = {key: query.get(key) for key in _FILTERS}
    for key in _IDENTIFIERS:
        if filters[key] is not None and not re.fullmatch(BIGINT_REGEX, filters[key]):
            raise api_error(400)
    for key, choices in _ENUMS.items():
        if filters[key] is not None and filters[key] not in choices:
            raise api_error(400)
    trace = filters["trace_id"]
    if trace is not None and not re.fullmatch(TRACE_ID_REGEX, trace):
        raise api_error(400)
    try:
        for key in _TIMES:
            if filters[key] is not None:
                filters[key] = (
                    _timestamp(filters[key])
                    .isoformat(timespec="microseconds")
                    .replace("+00:00", "Z")
                )
        start, end = filters["started_from"], filters["started_to"]
        if start is not None and end is not None and start > end:
            raise ValueError("reversed interval")
    except ValueError:
        raise api_error(400) from None
    cursor = query.get("cursor")
    if cursor == "":
        raise api_error(400)
    return filters, int(significant), cursor


def _master(request: Request) -> bytes:
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    return master


def _dto(row: tuple) -> dict:
    result = dict(zip((*_COLUMNS, *_NAMES), row, strict=True))
    for key in (
        "trace_id",
        "user_id",
        "revision_id",
        "draft_id",
        "connection_id",
        "report_id",
    ):
        if result[key] is not None:
            result[key] = str(result[key])
    for key in ("started_at", "deadline_at", "finished_at"):
        if result[key] is not None:
            result[key] = rfc3339(result[key])
    return result


async def list_runs(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    filters, limit, cursor_value = _query(request)
    clauses = []
    params: dict[str, object] = {"limit": limit + 1}
    for key, value in filters.items():
        if value is None:
            continue
        if key in _TIMES:
            clauses.append(
                f"run.started_at {'>=' if key == 'started_from' else '<'} %({key})s"
            )
            params[key] = _timestamp(value)
        else:
            column = "report.id" if key == "report_id" else f"run.{key}"
            clauses.append(f"{column} = %({key})s")
            params[key] = (
                int(value)
                if key in _IDENTIFIERS
                else UUID(value)
                if key == "trace_id"
                else value
            )
    if cursor_value is not None:
        try:
            timestamp, trace_number = cursors.decode(
                _master(request), _ENDPOINT, filters, cursor_value
            )
            params["last_started"] = _timestamp(timestamp)
            # D11's final key is a positive integer. UUID's unsigned integer + 1
            # preserves PostgreSQL UUID order and includes the all-zero UUID.
            params["last_trace"] = UUID(int=trace_number - 1)
        except (cursors.CursorInvalid, ValueError):
            raise api_error(400) from None
        clauses.append(
            "(run.started_at, run.trace_id) < (%(last_started)s, %(last_trace)s)"
        )
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    async with assist_connection(request.app.state.assist_pool) as conn:
        cursor = await conn.execute(
            f"SELECT {_SELECT}, app_user.login, report.id, report.slug, connection.name "
            "FROM run "
            "LEFT JOIN app_user ON app_user.id = run.user_id "
            "LEFT JOIN report_revision ON report_revision.id = run.revision_id "
            "LEFT JOIN report ON report.id = COALESCE(report_revision.report_id, run.draft_id) "
            "LEFT JOIN connection ON connection.id = run.connection_id"
            f"{where} ORDER BY run.started_at DESC, run.trace_id DESC LIMIT %(limit)s",
            params,
        )
        rows = await cursor.fetchall()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            _master(request), _ENDPOINT, filters, (rfc3339(last[8]), last[0].int + 1)
        )
    return UTF8JSONResponse(
        {"items": [_dto(row) for row in page], "next_cursor": next_cursor}
    )

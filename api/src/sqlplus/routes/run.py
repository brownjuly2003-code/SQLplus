"""Run and drill endpoints (docs/API.md «Run и drill»)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping, Sequence
from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)
from starlette.responses import StreamingResponse

from sqlplus.app import (
    UTF8JSONResponse,
    access_denied,
    api_error,
    error_envelope,
    service_unavailable,
)
from sqlplus.asyncutil import shield_cleanup
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.execution import (
    AssistUnavailable,
    CsvOptions,
    InvalidParameter,
    InvalidRequest,
    RowLink,
    RunCreate,
    StreamError,
    TerminalOutcome,
    adapt_prepared,
    create_run_async,
    finish_run_async,
    normalize_sort,
    open_run_stream,
    prepare_parameter_hash,
    resolve_budget,
)
from sqlplus.execution.watch import RunWatcher
from sqlplus.report_access import (
    PublishedView,
    load_published_view,
    published_view_stage,
)
from sqlplus.routes.base import BIGINT_REGEX, Op, stub_router
from sqlplus.sessions import Principal, require_guard
from sqlplus.strict_json import read_strict_body

EXECUTION_ERRORS = (400, 401, 403, 404, 409, 422, 502, 503, 504)
_ROLES = ("viewer", "author", "admin")
_VIEW_GUARD = require_guard(*_ROLES, stages=(published_view_stage,))
_ID = re.compile(f"(?:{BIGINT_REGEX})")
_NDJSON = "application/x-ndjson; charset=utf-8"
_CSV = "text/csv; charset=utf-8"


class _WatchedStreamingResponse(StreamingResponse):
    def __init__(
        self,
        content: AsyncIterator[bytes],
        watcher: RunWatcher,
        stream: object,
        media_type: str = _NDJSON,
    ):
        super().__init__(content, media_type=media_type)
        self.watcher = watcher
        self.stream = stream

    async def listen_for_disconnect(self, _receive: object) -> None:
        await self.watcher.wait_finished()

    async def __call__(self, scope: object, receive: object, send: object) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await shield_cleanup(self.stream.aclose())
            finally:
                await shield_cleanup(self.watcher.close())


class _RunSortBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    column: StrictStr
    direction: StrictStr
    nulls: StrictStr


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    parameters: dict[str, object]
    sort: list[_RunSortBody] = Field(default_factory=list)
    offset: StrictInt = 0
    page_size: StrictInt = 100
    timeout_ms: StrictInt | None = None

    @field_validator("timeout_ms", mode="before")
    @classmethod
    def reject_null_timeout(cls, value: object) -> object:
        if value is None:
            raise ValueError("timeout_ms must be an integer")
        return value


class DrillRequest(BaseModel):
    """The link and the source row; target and mapping come from the revision."""

    model_config = ConfigDict(extra="forbid", strict=True)

    source_revision_id: StrictStr
    link_id: StrictStr
    values: dict[str, object]
    sort: list[_RunSortBody] = Field(default_factory=list)
    offset: StrictInt = 0
    page_size: StrictInt = 100

    @model_validator(mode="after")
    def valid_ids(self) -> DrillRequest:
        if not _ID.fullmatch(self.source_revision_id) or not _ID.fullmatch(
            self.link_id
        ):
            raise ValueError("invalid id")
        return self


async def _run_status_stage(request: Request, principal: Principal) -> None:
    if request.query_params:
        raise api_error(400)
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                "SELECT trace_id, user_id, revision_id, draft_id, connection_id, "
                "kind, status, completeness, started_at, deadline_at, finished_at, "
                "row_count, byte_count, duration_ms, error_class, sql_hash, "
                "schema_fingerprint_seen FROM run WHERE trace_id = %s "
                "AND (user_id = %s OR %s = 'admin')",
                (
                    UUID(request.path_params["trace_id"]),
                    principal.user_id,
                    principal.role,
                ),
            )
        ).fetchone()
    if row is None:
        raise api_error(404)
    request.state.run_status = row


_STATUS_GUARD = require_guard(*_ROLES, stages=(_run_status_stage,))


async def _load_target_row(
    request: Request, connection_id: int
) -> dict[str, object] | None:
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                "SELECT id, host, port, dbname, username, sslmode, secret_provider, "
                "secret_payload, max_concurrency, is_active FROM connection "
                "WHERE id = %s",
                (connection_id,),
            )
        ).fetchone()
    if row is None:
        return None
    return dict(
        zip(
            (
                "id",
                "host",
                "port",
                "dbname",
                "username",
                "sslmode",
                "secret_provider",
                "secret_payload",
                "max_concurrency",
                "is_active",
            ),
            row,
            strict=True,
        )
    )


def _parameter_error(request: Request, error: InvalidParameter) -> Response:
    return error_envelope(
        request,
        status_code=400,
        error_class="invalid_parameter",
        message="Некорректный параметр отчёта",
        details=error.details.as_dict(),
    )


async def _execute(
    request: Request,
    principal: Principal,
    published: PublishedView,
    *,
    kind: str,
    parameters: Mapping[str, object],
    sort: Sequence[_RunSortBody],
    offset: int,
    runtime: Mapping[str, object],
    csv: CsvOptions | None = None,
) -> Response:
    """Run one published revision as `kind`; view and drill share every step.

    With `csv` the run is an export: the same steps under `export_budget`,
    and a CSV body without row links.
    """
    try:
        budget = resolve_budget(
            kind,
            connection_budget=published.connection_budget,
            revision_budget=(
                published.revision_budget if csv is None else published.export_budget
            ),
            runtime=runtime,
            offset=offset,
            connection_max_concurrency=published.connection_max_concurrency,
        )
    except InvalidRequest:
        raise api_error(400) from None
    try:
        prepared = prepare_parameter_hash(parameters, published.parameters)
        normalized_sort = normalize_sort(
            [item.model_dump() for item in sort],
            published.sort_columns,
            published.sort_contract,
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
                        kind=kind,
                        revision_id=published.revision_id,
                        draft_id=None,
                        connection_id=published.connection_id,
                        params_hash=prepared.params_hash,
                        budget=budget,
                        sql_text=published.sql_text,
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
        bound_values = adapt_prepared(prepared, published.parameters)
    except InvalidParameter as error:
        async with assist_connection(request.app.state.assist_pool) as conn:
            await finish_run_async(
                conn, run.trace_id, TerminalOutcome("failed", None, "invalid_parameter")
            )
        await watcher.close()
        return _parameter_error(request, error)

    async def load_row() -> dict[str, object] | None:
        return await _load_target_row(request, published.connection_id)

    try:
        stream = await open_run_stream(
            run=run,
            committed_monotonic=committed_monotonic,
            user_id=principal.user_id,
            connection_id=published.connection_id,
            registry=request.app.state.target_pools,
            load_row=load_row,
            admission=request.app.state.admission,
            assist_pool=request.app.state.assist_pool,
            bind_sql=published.bind_sql,
            bound_values=bound_values,
            expected_fingerprint=published.schema_fingerprint,
            output_columns=published.output_columns,
            normalized_sort=normalized_sort,
            budget=budget,
            can_view_pii=published.can_view_pii,
            labels=published.labels,
            watcher=watcher,
            links=() if csv is not None else published.links,
            csv=csv,
        )
    except StreamError as error:
        await watcher.close()
        return error_envelope(
            request,
            status_code=error.http_status,
            error_class=error.error_class,
            message="Ошибка выполнения отчёта",
            details={"message_key": error.message_key, "retryable": error.retryable},
        )
    except BaseException:
        await watcher.close()
        raise

    async def records() -> AsyncIterator[bytes]:
        watcher.bind_operation()
        async with stream:
            async for record in stream:
                yield record

    return _WatchedStreamingResponse(
        records(), watcher, stream, _NDJSON if csv is None else _CSV
    )


async def run_report(
    request: Request, principal: Annotated[Principal, Depends(_VIEW_GUARD)]
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, RunRequest)
    runtime: dict[str, object] = {"page_size": body.page_size}
    if body.timeout_ms is not None:
        runtime["timeout_ms"] = body.timeout_ms
    return await _execute(
        request,
        principal,
        request.state.published_view,
        kind="view",
        parameters=body.parameters,
        sort=body.sort,
        offset=body.offset,
        runtime=runtime,
    )


def _mapped_parameters(
    values: Mapping[str, object], source: PublishedView, link: RowLink
) -> dict[str, object]:
    """Target parameters of one source row, or 400 for a row the link cannot take.

    `values` names source columns: only visible `none` ones, and at least the
    trigger and every mapping source. A NULL trigger never made a link.
    """
    disclosable = {
        column.name
        for column in source.output_columns
        if column.visible and column.sensitivity == "none"
    }
    needed = {link.trigger_column, *(column for _, column in link.mapping)}
    if (
        not set(values) <= disclosable
        or not needed <= set(values)
        or values[link.trigger_column] is None
    ):
        raise api_error(400)
    return {parameter: values[column] for parameter, column in link.mapping}


async def drill_report(
    request: Request, principal: Annotated[Principal, Depends(_VIEW_GUARD)]
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, DrillRequest)
    source: PublishedView = request.state.published_view
    # `source.links` holds only the links of the current published revision
    # whose target is published with the sealed contract and viewable by this
    # principal: a foreign, stale or forbidden link is the same denial.
    link = next(
        (item for item in source.links if str(item.link_id) == body.link_id), None
    )
    if link is None or body.source_revision_id != str(source.revision_id):
        raise access_denied()
    async with assist_connection(request.app.state.assist_pool) as conn:
        target = await load_published_view(
            conn, principal, report_id=link.target_report_id
        )
    if target is None or target.param_contract_hash != link.target_param_contract_hash:
        raise access_denied()
    return await _execute(
        request,
        principal,
        target,
        kind="drill",
        parameters=_mapped_parameters(body.values, source, link),
        sort=body.sort,
        offset=body.offset,
        runtime={"page_size": body.page_size},
    )


async def get_run_status(
    request: Request, _principal: Annotated[Principal, Depends(_STATUS_GUARD)]
) -> Response:
    row = request.state.run_status
    return UTF8JSONResponse(
        {
            "trace_id": str(row[0]),
            "user_id": str(row[1]),
            "revision_id": None if row[2] is None else str(row[2]),
            "draft_id": None if row[3] is None else str(row[3]),
            "connection_id": None if row[4] is None else str(row[4]),
            "kind": row[5],
            "status": row[6],
            "completeness": row[7],
            "started_at": rfc3339(row[8]),
            "deadline_at": rfc3339(row[9]),
            "finished_at": None if row[10] is None else rfc3339(row[10]),
            "row_count": row[11],
            "byte_count": row[12],
            "duration_ms": row[13],
            "error_class": row[14],
            "sql_hash": row[15],
            "schema_fingerprint_seen": row[16],
        }
    )


router = stub_router(
    "run",
    [
        Op("POST", "/api/v1/reports/{slug}/run", 200, EXECUTION_ERRORS),
        Op("POST", "/api/v1/reports/{slug}/drill", 200, EXECUTION_ERRORS),
        Op("GET", "/api/v1/runs/{trace_id}", 200, (400, 401, 404, 503)),
    ],
    handlers={
        ("POST", "/api/v1/reports/{slug}/run"): run_report,
        ("POST", "/api/v1/reports/{slug}/drill"): drill_report,
        ("GET", "/api/v1/runs/{trace_id}"): get_run_status,
    },
)

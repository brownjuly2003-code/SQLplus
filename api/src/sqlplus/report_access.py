"""Published report view stage shared by execution and later read routes."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from sqlplus.app import access_denied
from sqlplus.db import assist_connection
from sqlplus.execution import OutputColumn, ParameterSpec, RevisionColumn
from sqlplus.sessions import Principal


@dataclass(frozen=True, slots=True)
class PublishedView:
    revision_id: int
    connection_id: int
    sql_text: str
    bind_sql: str
    schema_fingerprint: str
    sort_contract: list[dict[str, object]]
    revision_budget: dict[str, object]
    connection_budget: dict[str, object]
    connection_max_concurrency: int
    can_view_pii: bool
    parameters: list[ParameterSpec]
    sort_columns: list[RevisionColumn]
    output_columns: list[OutputColumn]
    labels: dict[str, tuple[str, object]]


async def published_view_stage(request: Request, principal: Principal) -> None:
    """Resolve one authorized published revision without a slug oracle."""
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await (
            await conn.execute(
                "SELECT rev.id, r.connection_id, rev.sql_text, rev.bind_sql, "
                "rev.schema_fingerprint, rev.sort_contract, rev.budget, "
                "c.default_budget, c.max_concurrency, "
                "EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
                "AND a.can_view AND (a.user_id = %(user_id)s OR a.role = %(role)s)), "
                "EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
                "AND a.can_view_pii AND (a.user_id = %(user_id)s OR a.role = %(role)s)) "
                "FROM report r JOIN report_revision rev ON rev.id = r.published_revision_id "
                "JOIN connection c ON c.id = r.connection_id "
                "WHERE lower(r.slug) = lower(%(slug)s)",
                {
                    "slug": request.path_params["slug"],
                    "user_id": principal.user_id,
                    "role": principal.role,
                },
            )
        ).fetchone()
        if row is None or not row[9]:
            raise access_denied()
        revision_id = int(row[0])
        parameter_rows = await (
            await conn.execute(
                "SELECT name, pg_type, ui_type, required, default_value, "
                "allowed_values FROM revision_parameter WHERE revision_id = %s "
                "ORDER BY position",
                (revision_id,),
            )
        ).fetchall()
        column_rows = await (
            await conn.execute(
                "SELECT name, label, format, visible, sortable, is_key, sensitivity "
                "FROM revision_column WHERE revision_id = %s ORDER BY position",
                (revision_id,),
            )
        ).fetchall()
    request.state.published_view = PublishedView(
        revision_id=revision_id,
        connection_id=int(row[1]),
        sql_text=str(row[2]),
        bind_sql=str(row[3]),
        schema_fingerprint=str(row[4]),
        sort_contract=list(row[5]),
        revision_budget=dict(row[6]),
        connection_budget=dict(row[7]),
        connection_max_concurrency=int(row[8]),
        can_view_pii=bool(row[10]),
        parameters=[
            ParameterSpec(
                name=str(item[0]),
                pg_type=str(item[1]),
                ui_type=str(item[2]),
                required=bool(item[3]),
                default_value=item[4],
                allowed_values=None if item[5] is None else tuple(item[5]),
            )
            for item in parameter_rows
        ],
        sort_columns=[
            RevisionColumn(str(item[0]), bool(item[4]), bool(item[5]))
            for item in column_rows
        ],
        output_columns=[
            OutputColumn(str(item[0]), bool(item[3]), str(item[6]))
            for item in column_rows
        ],
        labels={str(item[0]): (str(item[1]), item[2]) for item in column_rows},
    )

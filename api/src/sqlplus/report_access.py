"""Published report view stage shared by execution and later read routes."""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
from fastapi import Request

from sqlplus.app import access_denied
from sqlplus.db import assist_connection
from sqlplus.execution import OutputColumn, ParameterSpec, RevisionColumn, RowLink
from sqlplus.sessions import Principal

_VIEW_SQL = (
    "SELECT rev.id, r.connection_id, rev.sql_text, rev.bind_sql, "
    "rev.schema_fingerprint, rev.sort_contract, rev.budget, "
    "c.default_budget, c.max_concurrency, "
    "EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
    "AND a.can_view AND (a.user_id = %(user_id)s OR a.role = %(role)s)), "
    "EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
    "AND a.can_view_pii AND (a.user_id = %(user_id)s OR a.role = %(role)s)), "
    "r.id, rev.param_contract_hash, "
    "EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = r.id "
    "AND a.can_export AND (a.user_id = %(user_id)s OR a.role = %(role)s)), "
    "rev.export_allowed, rev.export_budget "
    "FROM report r JOIN report_revision rev ON rev.id = r.published_revision_id "
    "JOIN connection c ON c.id = r.connection_id "
)
_BY_SLUG = "WHERE lower(r.slug) = lower(%(slug)s)"
_BY_ID = "WHERE r.id = %(report_id)s"
# A link is followable while its target is published with the contract the
# link was sealed against and the same principal may view that target.
_LINKS_SQL = (
    "SELECT l.id, l.trigger_column, l.label, t.slug, l.mapping, t.id, "
    "l.target_param_contract_hash FROM revision_link l "
    "JOIN report t ON t.id = l.target_report_id "
    "JOIN report_revision tr ON tr.id = t.published_revision_id "
    "WHERE l.revision_id = %(revision_id)s "
    "AND tr.param_contract_hash = l.target_param_contract_hash "
    "AND EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = t.id "
    "AND a.can_view AND (a.user_id = %(user_id)s OR a.role = %(role)s)) "
    "ORDER BY l.id"
)


def sees_report(alias: str) -> str:
    """SQL condition: an author or admin sees report `alias` as GET report does.

    With can_edit in any state, with can_view once it is published. Only the
    authoring routes ask, and a viewer never reaches them. Binds `%(user_id)s`
    and `%(role)s`.
    """
    return (
        f"EXISTS (SELECT 1 FROM report_acl a WHERE a.report_id = {alias}.id "
        "AND (a.user_id = %(user_id)s OR a.role = %(role)s) AND (a.can_edit OR "
        f"(a.can_view AND {alias}.published_revision_id IS NOT NULL)))"
    )


@dataclass(frozen=True, slots=True)
class PublishedView:
    report_id: int
    revision_id: int
    connection_id: int
    sql_text: str
    bind_sql: str
    schema_fingerprint: str
    param_contract_hash: str
    sort_contract: list[dict[str, object]]
    revision_budget: dict[str, object]
    connection_budget: dict[str, object]
    connection_max_concurrency: int
    can_view_pii: bool
    can_export: bool
    export_allowed: bool
    export_budget: dict[str, object]
    parameters: list[ParameterSpec]
    sort_columns: list[RevisionColumn]
    output_columns: list[OutputColumn]
    labels: dict[str, tuple[str, object]]
    links: tuple[RowLink, ...]


def _row_links(
    rows: list[tuple[object, ...]], disclosable: set[str]
) -> tuple[RowLink, ...]:
    """Links whose trigger and mapping sources are visible `none` columns.

    PUT draft and seal already refuse anything else; a row that reached the
    table another way is not offered and cannot be followed.
    """
    links: list[RowLink] = []
    for item in rows:
        mapping = item[4]
        if not isinstance(mapping, dict) or not all(
            type(column) is str for column in mapping.values()
        ):
            continue
        if not {str(item[1]), *mapping.values()} <= disclosable:
            continue
        links.append(
            RowLink(
                link_id=int(item[0]),
                trigger_column=str(item[1]),
                label=str(item[2]),
                target_slug=str(item[3]),
                mapping=tuple(sorted(mapping.items())),
                target_report_id=int(item[5]),
                target_param_contract_hash=str(item[6]),
            )
        )
    return tuple(links)


async def load_published_view(
    conn: psycopg.AsyncConnection[object],
    principal: Principal,
    *,
    slug: str | None = None,
    report_id: int | None = None,
) -> PublishedView | None:
    """The published revision of one report, or None when it is not viewable.

    A missing report, an unpublished one and a missing `can_view` are the same
    answer: the caller turns None into `denied` without a reason.
    """
    scope = {"user_id": principal.user_id, "role": principal.role}
    row = await (
        await conn.execute(
            _VIEW_SQL + (_BY_ID if slug is None else _BY_SLUG),
            {**scope, "slug": slug, "report_id": report_id},
        )
    ).fetchone()
    if row is None or not row[9]:
        return None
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
    link_rows = await (
        await conn.execute(_LINKS_SQL, {**scope, "revision_id": revision_id})
    ).fetchall()
    return PublishedView(
        report_id=int(row[11]),
        revision_id=revision_id,
        connection_id=int(row[1]),
        sql_text=str(row[2]),
        bind_sql=str(row[3]),
        schema_fingerprint=str(row[4]),
        param_contract_hash=str(row[12]),
        sort_contract=list(row[5]),
        revision_budget=dict(row[6]),
        connection_budget=dict(row[7]),
        connection_max_concurrency=int(row[8]),
        can_view_pii=bool(row[10]),
        can_export=bool(row[13]),
        export_allowed=bool(row[14]),
        export_budget=dict(row[15]),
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
        links=_row_links(
            link_rows,
            {str(item[0]) for item in column_rows if item[3] and item[6] == "none"},
        ),
    )


async def published_view_stage(request: Request, principal: Principal) -> None:
    """Resolve one authorized published revision without a slug oracle."""
    async with assist_connection(request.app.state.assist_pool) as conn:
        view = await load_published_view(
            conn, principal, slug=request.path_params["slug"]
        )
    if view is None:
        raise access_denied()
    request.state.published_view = view

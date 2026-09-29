"""Copy one immutable revision back into its report draft."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from sqlplus.app import ApiError, access_denied, api_error
from sqlplus.report_drafts import editable_draft
from sqlplus.sessions import Principal


async def rollback_draft(
    conn: AsyncConnection[Any],
    slug: str,
    principal: Principal,
    report_id: int,
    version: int,
    revision_id: int,
) -> dict[str, object]:
    allowed = await (
        await conn.execute(
            "SELECT 1 FROM report r "
            "JOIN connection c ON c.id = r.connection_id AND c.is_active "
            "JOIN report_acl a ON a.report_id = r.id AND a.can_edit "
            "AND (a.user_id = %(user_id)s OR a.role = %(role)s) "
            "JOIN connection_acl ca ON ca.connection_id = c.id AND ca.can_use "
            "AND (ca.user_id = %(user_id)s OR ca.role = %(role)s) "
            "WHERE r.id = %(report_id)s FOR SHARE OF r, c, a, ca",
            {
                "report_id": report_id,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
    ).fetchone()
    if allowed is None:
        raise access_denied()
    exists = await (
        await conn.execute(
            "SELECT 1 FROM report_revision WHERE id = %s AND report_id = %s",
            (revision_id, report_id),
        )
    ).fetchone()
    if exists is None:
        raise api_error(404)

    changed = await (
        await conn.execute(
            "UPDATE report_draft d SET version = d.version + 1, "
            "sql_text = rev.sql_text, visualization = rev.visualization, "
            "chart_config = rev.chart_config, sort_contract = rev.sort_contract, "
            "budget = rev.budget, export_budget = rev.export_budget, "
            "export_allowed = rev.export_allowed, base_revision_id = rev.id, "
            "updated_by = %s, updated_at = clock_timestamp(), "
            "last_preview_at = NULL, schema_fingerprint = NULL "
            "FROM report_revision rev WHERE d.report_id = %s "
            "AND d.version = %s AND rev.id = %s AND rev.report_id = d.report_id "
            "RETURNING d.version",
            (principal.user_id, report_id, version, revision_id),
        )
    ).fetchone()
    if changed is None:
        raise ApiError(409, "conflict", "Конфликт", "resource.conflict")

    for table in ("draft_link", "draft_parameter", "draft_column"):
        await conn.execute(f"DELETE FROM {table} WHERE draft_id = %s", (report_id,))
    copies = (
        (
            "draft_parameter",
            "revision_parameter",
            (
                "name, pg_type, ui_type, required, default_value, allowed_values, "
                "sensitivity, position"
            ),
        ),
        (
            "draft_column",
            "revision_column",
            (
                "name, pg_type, label, format, visible, sortable, is_key, "
                "is_link_trigger, sensitivity, position"
            ),
        ),
        (
            "draft_link",
            "revision_link",
            (
                "trigger_column, target_report_id, target_param_contract_hash, "
                "mapping, label, mode"
            ),
        ),
    )
    for target, source, fields in copies:
        await conn.execute(
            f"INSERT INTO {target} (draft_id, {fields}) "
            f"SELECT %s, {fields} FROM {source} WHERE revision_id = %s",
            (report_id, revision_id),
        )
    return await editable_draft(conn, slug, principal)

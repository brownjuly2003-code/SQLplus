"""Load the authoring draft contract after checking report edit rights."""

from __future__ import annotations

from typing import Any

from sqlplus.app import access_denied, api_error
from sqlplus.clock import rfc3339
from sqlplus.sessions import Principal


async def editable_draft(
    conn: Any, slug: str, principal: Principal
) -> dict[str, object]:
    row = await (
        await conn.execute(
            "SELECT r.id, r.connection_id, r.slug, d.version, d.sql_text, "
            "d.visualization, d.chart_config, d.sort_contract, d.budget, "
            "d.export_budget, d.export_allowed, d.base_revision_id, "
            "d.updated_by, d.updated_at, d.last_preview_at, "
            "d.schema_fingerprint, EXISTS ("
            "SELECT 1 FROM report_acl a WHERE a.report_id = r.id AND a.can_edit "
            "AND (a.user_id = %(user_id)s OR a.role = %(role)s)) "
            "FROM report r JOIN report_draft d ON d.report_id = r.id "
            "WHERE lower(r.slug) = lower(%(slug)s)",
            {
                "slug": slug,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
    ).fetchone()
    if row is None:
        raise api_error(404)
    if not row[16]:
        raise access_denied()
    report_id = int(row[0])
    parameters = await (
        await conn.execute(
            "SELECT name, pg_type, ui_type, required, default_value, "
            "allowed_values, sensitivity, position FROM draft_parameter "
            "WHERE draft_id = %s ORDER BY position",
            (report_id,),
        )
    ).fetchall()
    columns = await (
        await conn.execute(
            "SELECT name, pg_type, label, format, visible, sortable, is_key, "
            "is_link_trigger, sensitivity, position FROM draft_column "
            "WHERE draft_id = %s ORDER BY position",
            (report_id,),
        )
    ).fetchall()
    links = await (
        await conn.execute(
            "SELECT id, trigger_column, target_report_id, "
            "target_param_contract_hash, mapping, label, mode FROM draft_link "
            "WHERE draft_id = %s ORDER BY id",
            (report_id,),
        )
    ).fetchall()
    return {
        "report_id": str(report_id),
        "connection_id": str(row[1]),
        "slug": row[2],
        "version": row[3],
        "sql_text": row[4],
        "visualization": row[5],
        "chart_config": row[6],
        "sort_contract": row[7],
        "budget": row[8],
        "export_budget": row[9],
        "export_allowed": row[10],
        "base_revision_id": None if row[11] is None else str(row[11]),
        "updated_by": str(row[12]),
        "updated_at": rfc3339(row[13]),
        "last_preview_at": None if row[14] is None else rfc3339(row[14]),
        "schema_fingerprint": row[15],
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
        "links": [
            {
                "link_id": str(item[0]),
                "trigger_column": item[1],
                "target_report_id": str(item[2]),
                "target_param_contract_hash": item[3],
                "mapping": item[4],
                "label": item[5],
                "mode": item[6],
            }
            for item in links
        ],
    }

"""Portable Git-format projection of one sealed report revision."""

from __future__ import annotations

from typing import Any

from psycopg import Connection


class RevisionGitError(ValueError):
    """A safe operator-facing revision format failure."""


def export_payload(
    conn: Connection[Any], slug: str, revision_id: int
) -> dict[str, object]:
    row = conn.execute(
        "SELECT r.id, r.slug, r.title, r.description, r.folder, "
        "v.revision_no, v.source_draft_version, v.sql_text, v.sql_hash, "
        "v.visualization, v.chart_config, v.sort_contract, v.budget, "
        "v.export_budget, v.export_allowed, v.param_contract_hash, "
        "v.schema_fingerprint, v.note "
        "FROM report r JOIN report_revision v ON v.report_id = r.id "
        "WHERE lower(r.slug) = lower(%s) AND v.id = %s",
        (slug, revision_id),
    ).fetchone()
    if row is None:
        raise RevisionGitError("revisions export: revision not found for slug")
    report = dict(
        zip(("slug", "title", "description", "folder"), row[1:5], strict=True)
    )
    revision = dict(
        zip(
            (
                "revision_no",
                "source_draft_version",
                "sql_text",
                "sql_hash",
                "visualization",
                "chart_config",
                "sort_contract",
                "budget",
                "export_budget",
                "export_allowed",
                "param_contract_hash",
                "schema_fingerprint",
                "note",
            ),
            row[5:],
            strict=True,
        )
    )
    collections = (
        (
            "parameters",
            (
                "SELECT name, pg_type, ui_type, required, default_value, "
                "allowed_values, sensitivity, position FROM revision_parameter "
                "WHERE revision_id = %s ORDER BY position"
            ),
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
        ),
        (
            "columns",
            (
                "SELECT name, pg_type, label, format, visible, sortable, is_key, "
                "is_link_trigger, sensitivity, position FROM revision_column "
                "WHERE revision_id = %s ORDER BY position"
            ),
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
        ),
        (
            "links",
            (
                "SELECT l.trigger_column, t.slug, l.target_param_contract_hash, "
                "l.mapping, l.label, l.mode FROM revision_link l "
                "JOIN report t ON t.id = l.target_report_id "
                "WHERE l.revision_id = %s ORDER BY l.id"
            ),
            (
                "trigger_column",
                "target_slug",
                "target_param_contract_hash",
                "mapping",
                "label",
                "mode",
            ),
        ),
    )
    for name, query, fields in collections:
        rows = conn.execute(query, (revision_id,)).fetchall()
        revision[name] = [dict(zip(fields, item, strict=True)) for item in rows]
    return {"format_version": 1, "report": report, "revision": revision}

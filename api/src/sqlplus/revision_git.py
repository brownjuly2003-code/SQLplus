"""Portable Git-format projection of one sealed report revision."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from sqlplus.app import ApiError
from sqlplus.jcs import canonicalize
from sqlplus.report_seal import _validate_draft
from sqlplus.strict_json import parse_strict_json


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


_REPORT_KEYS = {"slug", "title", "description", "folder"}
_REVISION_KEYS = {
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
    "parameters",
    "columns",
    "links",
}
_PARAMETER_KEYS = {
    "name",
    "pg_type",
    "ui_type",
    "required",
    "default_value",
    "allowed_values",
    "sensitivity",
    "position",
}
_COLUMN_KEYS = {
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
}
_LINK_KEYS = {
    "trigger_column",
    "target_slug",
    "target_param_contract_hash",
    "mapping",
    "label",
    "mode",
}


def _object(value: object, keys: set[str]) -> bool:
    return type(value) is dict and value.keys() == keys


def _invalid() -> RevisionGitError:
    return RevisionGitError("revisions import: invalid Git revision")


def read_payload(path: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    raw = path.read_bytes()
    try:
        payload = parse_strict_json(raw)
        if canonicalize(payload).encode("utf-8") != raw:
            raise _invalid()
    except ValueError:
        raise _invalid() from None
    if not _object(payload, {"format_version", "report", "revision"}):
        raise _invalid()
    if type(payload["format_version"]) is not int or payload["format_version"] != 1:
        raise _invalid()
    report = payload["report"]
    revision = payload["revision"]
    if not _object(report, _REPORT_KEYS) or not _object(revision, _REVISION_KEYS):
        raise _invalid()
    if any(type(report[key]) is not str for key in _REPORT_KEYS):
        raise _invalid()
    if (
        any(
            type(revision[key]) is not str
            for key in (
                "sql_text",
                "sql_hash",
                "visualization",
                "param_contract_hash",
                "schema_fingerprint",
            )
        )
        or any(
            type(revision[key]) is not int or revision[key] < 1
            for key in ("revision_no", "source_draft_version")
        )
        or type(revision["export_allowed"]) is not bool
        or (revision["note"] is not None and type(revision["note"]) is not str)
        or (
            revision["chart_config"] is not None
            and type(revision["chart_config"]) is not dict
        )
        or type(revision["sort_contract"]) is not list
        or type(revision["budget"]) is not dict
        or type(revision["export_budget"]) is not dict
        or any(
            type(revision[key]) is not list
            for key in ("parameters", "columns", "links")
        )
    ):
        raise _invalid()
    for item in revision["parameters"]:
        if (
            not _object(item, _PARAMETER_KEYS)
            or any(
                type(item[key]) is not str
                for key in ("name", "pg_type", "ui_type", "sensitivity")
            )
            or type(item["required"]) is not bool
            or type(item["position"]) is not int
            or (
                item["allowed_values"] is not None
                and type(item["allowed_values"]) is not list
            )
        ):
            raise _invalid()
    for item in revision["columns"]:
        if (
            not _object(item, _COLUMN_KEYS)
            or any(
                type(item[key]) is not str
                for key in ("name", "pg_type", "label", "sensitivity")
            )
            or any(
                type(item[key]) is not bool
                for key in ("visible", "sortable", "is_key", "is_link_trigger")
            )
            or type(item["position"]) is not int
            or (item["format"] is not None and type(item["format"]) is not dict)
        ):
            raise _invalid()
    for item in revision["links"]:
        if (
            not _object(item, _LINK_KEYS)
            or any(
                type(item[key]) is not str
                for key in (
                    "trigger_column",
                    "target_slug",
                    "target_param_contract_hash",
                    "label",
                    "mode",
                )
            )
            or type(item["mapping"]) is not dict
            or not item["mapping"]
            or any(
                type(key) is not str or type(value) is not str
                for key, value in item["mapping"].items()
            )
        ):
            raise _invalid()
    try:
        bind_sql, sql_hash, param_hash = _validate_draft(
            {**revision, "last_preview_at": True}
        )
    except (ApiError, ValueError, TypeError, KeyError):
        raise _invalid() from None
    if (
        revision["sql_hash"] != sql_hash
        or revision["param_contract_hash"] != param_hash
    ):
        raise RevisionGitError("revisions import: revision hash mismatch")
    return report, revision, bind_sql


def _resolve_links(conn: Connection[Any], revision: dict[str, Any]) -> list[int]:
    columns = {item["name"]: item for item in revision["columns"]}
    resolved: list[int] = []
    for link in revision["links"]:
        trigger = columns.get(link["trigger_column"])
        if (
            trigger is None
            or not trigger["visible"]
            or not trigger["is_link_trigger"]
            or trigger["sensitivity"] != "none"
            or any(
                (source := columns.get(name)) is None
                or not source["visible"]
                or source["sensitivity"] != "none"
                for name in link["mapping"].values()
            )
        ):
            raise _invalid()
        target = conn.execute(
            "SELECT r.id, v.param_contract_hash, ARRAY("
            "SELECT p.name FROM revision_parameter p WHERE p.revision_id = v.id"
            ") FROM report r JOIN report_revision v "
            "ON v.id = r.published_revision_id "
            "WHERE lower(r.slug) = lower(%s) FOR SHARE OF r",
            (link["target_slug"],),
        ).fetchone()
        if (
            target is None
            or target[1] != link["target_param_contract_hash"]
            or not link["mapping"].keys() <= set(target[2])
        ):
            raise RevisionGitError("revisions import: link target is unavailable")
        resolved.append(int(target[0]))
    return resolved


def import_payload(
    conn: Connection[Any],
    report: dict[str, Any],
    revision: dict[str, Any],
    bind_sql: str,
    connection_id: int,
    owner_id: int,
) -> None:
    with conn.transaction():
        if (
            conn.execute(
                "SELECT 1 FROM connection WHERE id = %s AND is_active FOR SHARE",
                (connection_id,),
            ).fetchone()
            is None
        ):
            raise RevisionGitError("revisions import: connection not found")
        if (
            conn.execute(
                "SELECT 1 FROM app_user WHERE id = %s AND is_active FOR SHARE",
                (owner_id,),
            ).fetchone()
            is None
        ):
            raise RevisionGitError("revisions import: owner not found")
        if (
            conn.execute(
                "SELECT 1 FROM report WHERE lower(slug) = lower(%s)",
                (report["slug"],),
            ).fetchone()
            is not None
        ):
            raise RevisionGitError("revisions import: slug already exists")
        target_ids = _resolve_links(conn, revision)
        inserted = conn.execute(
            "INSERT INTO report (connection_id, slug, title, description, folder, owner_id) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (
                connection_id,
                report["slug"],
                report["title"],
                report["description"],
                report["folder"],
                owner_id,
            ),
        ).fetchone()
        assert inserted is not None
        report_id = int(inserted[0])
        conn.execute(
            "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
            (report_id, owner_id),
        )
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view, can_view_pii, "
            "can_export, can_edit, can_publish, can_manage_acl) "
            "VALUES (%s, %s, true, true, true, true, true, true)",
            (report_id, owner_id),
        )
        sealed = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, "
            "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
            "bind_sql, visualization, chart_config, sort_contract, budget, "
            "export_budget, export_allowed, param_contract_hash, "
            "schema_fingerprint, sealed_by, note) VALUES ("
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING id",
            (
                report_id,
                revision["revision_no"],
                "git-import-v1",
                revision["source_draft_version"],
                revision["sql_text"],
                revision["sql_hash"],
                bind_sql,
                revision["visualization"],
                None
                if revision["chart_config"] is None
                else Jsonb(revision["chart_config"]),
                Jsonb(revision["sort_contract"]),
                Jsonb(revision["budget"]),
                Jsonb(revision["export_budget"]),
                revision["export_allowed"],
                revision["param_contract_hash"],
                revision["schema_fingerprint"],
                owner_id,
                revision["note"],
            ),
        ).fetchone()
        assert sealed is not None
        revision_id = int(sealed[0])
        for item in revision["parameters"]:
            conn.execute(
                "INSERT INTO revision_parameter (revision_id, name, pg_type, "
                "ui_type, required, default_value, allowed_values, sensitivity, "
                "position) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    revision_id,
                    item["name"],
                    item["pg_type"],
                    item["ui_type"],
                    item["required"],
                    None
                    if item["default_value"] is None
                    else Jsonb(item["default_value"]),
                    None
                    if item["allowed_values"] is None
                    else Jsonb(item["allowed_values"]),
                    item["sensitivity"],
                    item["position"],
                ),
            )
        for item in revision["columns"]:
            conn.execute(
                "INSERT INTO revision_column (revision_id, name, pg_type, label, "
                "format, visible, sortable, is_key, is_link_trigger, sensitivity, "
                "position) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    revision_id,
                    item["name"],
                    item["pg_type"],
                    item["label"],
                    None if item["format"] is None else Jsonb(item["format"]),
                    item["visible"],
                    item["sortable"],
                    item["is_key"],
                    item["is_link_trigger"],
                    item["sensitivity"],
                    item["position"],
                ),
            )
        for item, target_id in zip(revision["links"], target_ids, strict=True):
            conn.execute(
                "INSERT INTO revision_link (revision_id, trigger_column, "
                "target_report_id, target_param_contract_hash, mapping, label, "
                "mode) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    revision_id,
                    item["trigger_column"],
                    target_id,
                    item["target_param_contract_hash"],
                    Jsonb(item["mapping"]),
                    item["label"],
                    item["mode"],
                ),
            )

"""Transactional draft seal and immutable revision projection."""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from sqlplus.app import ApiError, access_denied, api_error
from sqlplus.clock import rfc3339
from sqlplus.jcs import sha256_hex
from sqlplus.presentation import validate_presentation
from sqlplus.report_access import sees_report
from sqlplus.report_drafts import editable_draft
from sqlplus.sessions import Principal
from sqlplus.sqlcheck import validate_sql


def _seal_rejected(reason: str) -> ApiError:
    return ApiError(422, "sql_rejected", "SQL отклонён", f"seal.{reason}")


def _validate_draft(draft: dict[str, Any]) -> tuple[str, str, str]:
    sql_text = draft["sql_text"]
    if sql_text != unicodedata.normalize(
        "NFC", sql_text.replace("\r\n", "\n").replace("\r", "\n")
    ):
        raise _seal_rejected("noncanonical_sql")
    columns = sorted(draft["columns"], key=lambda item: item["position"])
    if (
        draft["last_preview_at"] is None
        or draft["schema_fingerprint"] is None
        or not columns
        or len({item["name"] for item in columns}) != len(columns)
        or any(item["name"] == "?column?" for item in columns)
    ):
        raise _seal_rejected("preview_required")
    schema_hash = sha256_hex(
        {
            "columns": [
                {"name": item["name"], "pg_type": item["pg_type"]} for item in columns
            ]
        }
    )
    if schema_hash != draft["schema_fingerprint"]:
        raise _seal_rejected("preview_required")

    try:
        validate_presentation(draft["visualization"], draft["chart_config"], columns)
    except ValueError:
        raise _seal_rejected("invalid_presentation") from None

    by_name = {item["name"]: item for item in columns}
    sort = draft["sort_contract"]
    if not isinstance(sort, list) or not sort:
        raise _seal_rejected("sort_contract_required")
    names: set[str] = set()
    ties: set[str] = set()
    for item in sort:
        if not isinstance(item, dict):
            raise _seal_rejected("invalid_sort_contract")
        name = item.get("column")
        column = by_name.get(name)
        if (
            not isinstance(name, str)
            or name in names
            or column is None
            or not column["sortable"]
            or item.get("direction") not in {"asc", "desc"}
            or item.get("nulls") not in {"first", "last"}
            or type(item.get("tie_breaker")) is not bool
            or (item["tie_breaker"] and not column["is_key"])
        ):
            raise _seal_rejected("invalid_sort_contract")
        names.add(name)
        if item["tie_breaker"]:
            ties.add(name)
    if not ties or ties != {item["name"] for item in columns if item["is_key"]}:
        raise _seal_rejected("sort_contract_required")

    parameters = draft["parameters"]
    if any(item["sensitivity"] != "none" for item in parameters):
        raise _seal_rejected("invalid_parameter_contract")
    tokenized = validate_sql(
        sql_text, {item["name"]: item["pg_type"] for item in parameters}
    )
    param_hash = sha256_hex(
        {
            "parameters": [
                {
                    "name": unicodedata.normalize("NFC", item["name"]),
                    "pg_type": unicodedata.normalize("NFC", item["pg_type"]),
                    "required": item["required"],
                }
                for item in sorted(
                    parameters,
                    key=lambda item: unicodedata.normalize("NFC", item["name"]).encode(
                        "utf-8"
                    ),
                )
            ]
        }
    )
    return (
        tokenized.bind_sql,
        hashlib.sha256(sql_text.encode("utf-8")).hexdigest(),
        param_hash,
    )


async def _validate_links(
    conn: AsyncConnection[Any], draft: dict[str, Any], principal: Principal
) -> None:
    columns = {item["name"]: item for item in draft["columns"]}
    for link in draft["links"]:
        trigger = columns.get(link["trigger_column"])
        if (
            trigger is None
            or not trigger["visible"]
            or not trigger["is_link_trigger"]
            or trigger["sensitivity"] != "none"
            or not link["mapping"]
            or any(
                not isinstance(name, str)
                or (source := columns.get(name)) is None
                or not source["visible"]
                or source["sensitivity"] != "none"
                for name in link["mapping"].values()
            )
        ):
            raise api_error(400)
        # A target the sealer does not see is refused as an unknown or stale
        # one, before its parameter names are compared.
        target = await (
            await conn.execute(
                "SELECT rr.param_contract_hash, ARRAY("
                "SELECT rp.name FROM revision_parameter rp WHERE rp.revision_id = rr.id"
                ") FROM report r "
                "JOIN report_revision rr ON rr.id = r.published_revision_id "
                "WHERE r.id = %(target)s AND " + sees_report("r"),
                {
                    "target": int(link["target_report_id"]),
                    "user_id": principal.user_id,
                    "role": principal.role,
                },
            )
        ).fetchone()
        if target is None or target[0] != link["target_param_contract_hash"]:
            raise ApiError(409, "conflict", "Конфликт", "resource.conflict")
        if not link["mapping"].keys() <= set(target[1]):
            raise api_error(400)


async def _copy_children(
    conn: AsyncConnection[Any], report_id: int, revision_id: int, draft: dict[str, Any]
) -> None:
    copies = (
        (
            "parameters",
            "revision_parameter",
            "draft_parameter",
            (
                "name, pg_type, ui_type, required, default_value, allowed_values, "
                "sensitivity, position"
            ),
        ),
        (
            "columns",
            "revision_column",
            "draft_column",
            (
                "name, pg_type, label, format, visible, sortable, is_key, "
                "is_link_trigger, sensitivity, position"
            ),
        ),
        (
            "links",
            "revision_link",
            "draft_link",
            (
                "trigger_column, target_report_id, target_param_contract_hash, "
                "mapping, label, mode"
            ),
        ),
    )
    for key, target, source, fields in copies:
        order = "id" if key == "links" else "position"
        rows = await (
            await conn.execute(
                f"INSERT INTO {target} (revision_id, {fields}) "
                f"SELECT %s, {fields} FROM {source} WHERE draft_id = %s "
                f"ORDER BY {order} RETURNING id",
                (revision_id, report_id),
            )
        ).fetchall()
        if len(rows) != len(draft[key]):
            raise RuntimeError("draft child count changed during seal")


async def revision_detail(
    conn: AsyncConnection[Any], revision_id: int
) -> dict[str, Any]:
    row = await (
        await conn.execute(
            "SELECT id, report_id, revision_no, seal_idempotency_key, "
            "source_draft_version, sql_text, sql_hash, visualization, "
            "chart_config, sort_contract, budget, export_budget, "
            "export_allowed, param_contract_hash, schema_fingerprint, "
            "sealed_by, sealed_at, note FROM report_revision WHERE id = %s",
            (revision_id,),
        )
    ).fetchone()
    assert row is not None
    fields = (
        "revision_id",
        "report_id",
        "revision_no",
        "seal_idempotency_key",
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
        "sealed_by",
        "sealed_at",
        "note",
    )
    detail = dict(zip(fields, row, strict=True))
    for name in ("revision_id", "report_id", "sealed_by"):
        detail[name] = str(detail[name])
    detail["sealed_at"] = rfc3339(detail["sealed_at"])
    collections = (
        (
            "parameters",
            "revision_parameter",
            (
                "name, pg_type, ui_type, required, default_value, allowed_values, "
                "sensitivity, position"
            ),
        ),
        (
            "columns",
            "revision_column",
            (
                "name, pg_type, label, format, visible, sortable, is_key, "
                "is_link_trigger, sensitivity, position"
            ),
        ),
        (
            "links",
            "revision_link",
            (
                "id, trigger_column, target_report_id, target_param_contract_hash, "
                "mapping, label, mode"
            ),
        ),
    )
    for key, table, fields in collections:
        order = "id" if key == "links" else "position"
        rows = await (
            await conn.execute(
                f"SELECT {fields} FROM {table} WHERE revision_id = %s ORDER BY {order}",
                (revision_id,),
            )
        ).fetchall()
        names = (
            (
                "link_id",
                "trigger_column",
                "target_report_id",
                "target_param_contract_hash",
                "mapping",
                "label",
                "mode",
            )
            if key == "links"
            else tuple(field.strip() for field in fields.split(","))
        )
        detail[key] = [dict(zip(names, item, strict=True)) for item in rows]
        if key == "links":
            for link in detail[key]:
                link["link_id"] = str(link["link_id"])
                link["target_report_id"] = str(link["target_report_id"])
    return detail


async def seal_draft(
    conn: AsyncConnection[Any],
    slug: str,
    principal: Principal,
    report_id: int,
    version: int,
    key: str,
    note: str | None,
) -> dict[str, Any]:
    permissions = await (
        await conn.execute(
            "SELECT r.id FROM report r "
            "JOIN connection c ON c.id = r.connection_id AND c.is_active "
            "JOIN report_acl a ON a.report_id = r.id AND a.can_edit "
            "AND (a.user_id = %(user_id)s OR a.role = %(role)s) "
            "JOIN connection_acl ca ON ca.connection_id = c.id AND ca.can_use "
            "AND (ca.user_id = %(user_id)s OR ca.role = %(role)s) "
            "WHERE r.id = %(report_id)s AND lower(r.slug) = lower(%(slug)s) "
            "FOR UPDATE OF r",
            {
                "report_id": report_id,
                "slug": slug,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
    ).fetchone()
    if permissions is None:
        raise access_denied()
    replay = await (
        await conn.execute(
            "SELECT id, source_draft_version, note FROM report_revision "
            "WHERE report_id = %s AND seal_idempotency_key = %s",
            (report_id, key),
        )
    ).fetchone()
    if replay is not None:
        if replay[1] != version or replay[2] != note:
            raise ApiError(
                409, "idempotency_conflict", "Конфликт", "idempotency.conflict"
            )
        return await revision_detail(conn, int(replay[0]))
    locked = await (
        await conn.execute(
            "SELECT version FROM report_draft WHERE report_id = %s FOR UPDATE",
            (report_id,),
        )
    ).fetchone()
    if locked is None or locked[0] != version:
        raise ApiError(409, "conflict", "Конфликт", "resource.conflict")
    draft = await editable_draft(conn, slug, principal)
    bind_sql, sql_hash, param_hash = _validate_draft(draft)
    await _validate_links(conn, draft, principal)
    revision_no = await (
        await conn.execute(
            "SELECT COALESCE(max(revision_no), 0) + 1 FROM report_revision "
            "WHERE report_id = %s",
            (report_id,),
        )
    ).fetchone()
    assert revision_no is not None
    inserted = await (
        await conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, "
            "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
            "bind_sql, visualization, chart_config, sort_contract, budget, "
            "export_budget, export_allowed, param_contract_hash, "
            "schema_fingerprint, sealed_by, note) VALUES (%s, %s, %s, %s, "
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                report_id,
                revision_no[0],
                key,
                version,
                draft["sql_text"],
                sql_hash,
                bind_sql,
                draft["visualization"],
                None if draft["chart_config"] is None else Jsonb(draft["chart_config"]),
                Jsonb(draft["sort_contract"]),
                Jsonb(draft["budget"]),
                Jsonb(draft["export_budget"]),
                draft["export_allowed"],
                param_hash,
                draft["schema_fingerprint"],
                principal.user_id,
                note,
            ),
        )
    ).fetchone()
    assert inserted is not None
    revision_id = int(inserted[0])
    await _copy_children(conn, report_id, revision_id, draft)
    return await revision_detail(conn, revision_id)

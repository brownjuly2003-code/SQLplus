from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
from psycopg.conninfo import make_conninfo

MARKER = "…[truncated]"


@dataclass
class SerializationResult:
    row_count: int
    byte_count: int
    completeness: str
    truncation_reasons: list[str]
    truncated_cells: int
    max_input_text_chars: int
    fetch_calls: int = 0
    max_fetch_size: int = 0


class NullSink:
    def __init__(self) -> None:
        self.byte_count = 0
        self.write_count = 0
        self.last_write = b""

    def write(self, data: bytes) -> None:
        self.byte_count += len(data)
        self.write_count += 1
        self.last_write = data


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    raise TypeError(f"unsupported value: {type(value).__name__}")


def truncate_value(value: Any, *, cell_cap: int) -> tuple[Any, bool]:
    if cell_cap <= len(MARKER.encode("utf-8")):
        raise ValueError("cell_cap must leave room for the truncation marker")
    if isinstance(value, str):
        if len(value) <= cell_cap:
            encoded = value.encode("utf-8")
            if len(encoded) <= cell_cap:
                return value, False
        marker_bytes = MARKER.encode("utf-8")
        candidate = value[:cell_cap].encode("utf-8")
        prefix = candidate[: cell_cap - len(marker_bytes)].decode(
            "utf-8", errors="ignore"
        )
        return prefix + MARKER, True

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_json_default,
    ).encode("utf-8")
    if len(encoded) <= cell_cap:
        return value, False
    marker_bytes = MARKER.encode("utf-8")
    prefix = encoded[: cell_cap - len(marker_bytes)].decode("utf-8", errors="ignore")
    return prefix + MARKER, True


def serialize_rows(
    rows,
    sink: NullSink,
    *,
    cell_cap: int,
    byte_cap: int,
    masked_columns: set[int] | None = None,
) -> SerializationResult:
    masked_columns = masked_columns or set()
    row_count = 0
    byte_count = 0
    truncated_cells_total = 0
    max_input_text_chars = 0
    cell_truncated = False
    byte_truncated = False

    for index, row in enumerate(rows):
        wire_values = []
        truncated_cells = []
        for column_index, value in enumerate(row):
            if column_index in masked_columns:
                value = "***"
            if isinstance(value, str):
                max_input_text_chars = max(max_input_text_chars, len(value))
            value, was_truncated = truncate_value(value, cell_cap=cell_cap)
            if was_truncated:
                truncated_cells.append(column_index)
                truncated_cells_total += 1
                cell_truncated = True
            wire_values.append(value)

        record = {
            "type": "row",
            "index": index,
            "values": wire_values,
            "links": [],
            "truncated_cells": truncated_cells,
        }
        encoded = (
            json.dumps(
                record,
                ensure_ascii=False,
                separators=(",", ":"),
                default=_json_default,
            ).encode("utf-8")
            + b"\n"
        )
        if byte_count + len(encoded) > byte_cap:
            byte_truncated = True
            break
        sink.write(encoded)
        byte_count += len(encoded)
        row_count += 1

    reasons = []
    if byte_truncated:
        reasons.append("byte_cap")
    if cell_truncated:
        reasons.append("cell_cap")
    completeness = "truncated" if reasons else "complete"
    return SerializationResult(
        row_count=row_count,
        byte_count=byte_count,
        completeness=completeness,
        truncation_reasons=reasons,
        truncated_cells=truncated_cells_total,
        max_input_text_chars=max_input_text_chars,
    )


def serialize_cursor(
    cursor,
    sink: NullSink,
    *,
    batch_size: int,
    cell_cap: int,
    byte_cap: int,
) -> SerializationResult:
    fetch_sizes: list[int] = []

    def cursor_rows():
        while True:
            batch = cursor.fetchmany(batch_size)
            fetch_sizes.append(len(batch))
            if not batch:
                return
            yield from batch

    result = serialize_rows(cursor_rows(), sink, cell_cap=cell_cap, byte_cap=byte_cap)
    result.fetch_calls = len(fetch_sizes)
    result.max_fetch_size = max(fetch_sizes, default=0)
    return result


def _conninfo(database: str) -> str:
    return make_conninfo(
        host="localhost",
        port=int(os.environ.get("SQLPLUS_PGPORT", "5432")),
        dbname=database,
        user="northwind_ro",
        application_name="sqlplus_s1b4_type_bounds",
    )


def probe_server_type_bounds(*, cell_cap: int) -> dict[str, dict[str, Any]]:
    query = """
    WITH samples(kind, source_text) AS (
        VALUES
          ('text', repeat('Ж', 100000)),
          ('bytea', decode(repeat('ab', 100000), 'hex')::text),
          ('jsonb', jsonb_build_object('value', repeat('x', 100000))::text),
          ('array', array_fill(repeat('x', 10), ARRAY[20000])::text)
    )
    SELECT kind,
           left(source_text, %s),
           octet_length(source_text) > %s
    FROM samples
    ORDER BY kind
    """
    result: dict[str, dict[str, Any]] = {}
    with psycopg.connect(_conninfo("northwind_1m"), autocommit=True) as connection:
        connection.execute("BEGIN READ ONLY")
        rows = connection.execute(query, (cell_cap + 1, cell_cap)).fetchall()
        connection.rollback()
    for kind, bounded_text, server_truncated in rows:
        serialized, client_truncated = truncate_value(bounded_text, cell_cap=cell_cap)
        result[kind] = {
            "server_truncated": server_truncated,
            "client_truncated": client_truncated,
            "driver_utf8_bytes": len(bounded_text.encode("utf-8")),
            "serialized_utf8_bytes": len(serialized.encode("utf-8")),
        }
    return result

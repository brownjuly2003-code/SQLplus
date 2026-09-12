from __future__ import annotations

import argparse
import gc
import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from serializer import NullSink, serialize_cursor

MIB = 1024 * 1024
BATCH_SIZE = 500
CELL_CAP = 65_536


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(percentile * len(ordered) + 0.999) - 1))
    return ordered[index]


def _conninfo(database: str, scenario: str) -> str:
    return make_conninfo(
        host="localhost",
        port=int(os.environ.get("SQLPLUS_PGPORT", "5432")),
        dbname=database,
        user="northwind_ro",
        application_name=f"sqlplus_s1b4_{scenario}",
    )


def _stream_query(
    connection: psycopg.Connection,
    query: str,
    *,
    byte_cap: int,
) -> dict[str, object]:
    connection.execute("BEGIN READ ONLY")
    connection.execute("SET LOCAL statement_timeout = '120s'")
    connection.execute("SET LOCAL idle_in_transaction_session_timeout = '120s'")
    sink = NullSink()
    try:
        with connection.cursor(name=f"s1b4_{uuid.uuid4().hex}") as cursor:
            cursor.execute(query)
            result = serialize_cursor(
                cursor,
                sink,
                batch_size=BATCH_SIZE,
                cell_cap=CELL_CAP,
                byte_cap=byte_cap,
            )
            time.sleep(0.02)
    finally:
        connection.rollback()
    return {
        "row_count": result.row_count,
        "byte_count": result.byte_count,
        "completeness": result.completeness,
        "truncation_reasons": result.truncation_reasons,
        "truncated_cells": result.truncated_cells,
        "max_input_text_chars": result.max_input_text_chars,
        "fetch_calls": result.fetch_calls,
        "max_fetch_size": result.max_fetch_size,
    }


def _run_once(connection: psycopg.Connection, scenario: str) -> dict[str, object]:
    if scenario == "client_truncate_50m":
        result = _stream_query(
            connection,
            "SELECT repeat('x', 50000000)",
            byte_cap=8 * MIB,
        )
        result["source_rows"] = 1
        return result
    if scenario == "server_truncate_50m":
        result = _stream_query(
            connection,
            "SELECT left(repeat('x', 50000000), 65537)",
            byte_cap=8 * MIB,
        )
        result["source_rows"] = 1
        return result
    if scenario == "stream_wide_100k_1m":
        result = _stream_query(
            connection,
            """
            SELECT item, left(repeat('x', 1000000), 65537)
            FROM generate_series(1, 100000) AS item
            """,
            byte_cap=8 * MIB,
        )
        result["source_rows"] = 100_000
        return result
    if scenario == "stream_normal_100k":
        result = _stream_query(
            connection,
            """
            SELECT order_id, product_id, unit_price, quantity, discount
            FROM order_details
            ORDER BY order_id, product_id
            LIMIT 100000
            """,
            byte_cap=64 * MIB,
        )
        result["source_rows"] = 100_000
        return result
    if scenario == "naive_fetchall_json":
        rows = connection.execute(
            """
            SELECT repeat('x', 1000000)
            FROM generate_series(1, 100)
            """
        ).fetchall()
        payload = json.dumps(rows, separators=(",", ":")).encode("utf-8")
        time.sleep(0.05)
        return {
            "row_count": len(rows),
            "source_rows": 100,
            "materialized_json_bytes": len(payload),
            "max_input_text_chars": max(len(row[0]) for row in rows),
            "truncated_cells": 0,
            "byte_count": len(payload),
            "max_fetch_size": len(rows),
        }
    raise ValueError(f"unknown scenario: {scenario}")


def _database_for(scenario: str) -> str:
    if scenario == "stream_normal_100k":
        return "northwind_100k"
    return "northwind_1m"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--warmups", type=int, required=True)
    parser.add_argument("--repetitions", type=int, required=True)
    parser.add_argument("--result-file", type=Path, required=True)
    parser.add_argument("--measure-start-file", type=Path, required=True)
    args = parser.parse_args()

    connection = psycopg.connect(
        _conninfo(_database_for(args.scenario), args.scenario),
        autocommit=True,
    )
    print("READY", flush=True)
    if sys.stdin.readline().strip() != "GO":
        raise RuntimeError("worker expected GO")

    for _ in range(args.warmups):
        _run_once(connection, args.scenario)
    gc.collect()
    args.measure_start_file.write_text("measure\n", encoding="utf-8", newline="\n")
    time.sleep(0.1)

    durations = []
    measured_results = []
    for _ in range(args.repetitions):
        started = time.perf_counter()
        measured_results.append(_run_once(connection, args.scenario))
        durations.append((time.perf_counter() - started) * 1_000)

    last = measured_results[-1]
    result = {
        **last,
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        "duration_p50_ms": round(statistics.median(durations), 4),
        "duration_p95_ms": round(_percentile(durations, 0.95), 4),
        "duration_max_ms": round(max(durations), 4),
        "truncated_cells": sum(
            int(sample["truncated_cells"]) for sample in measured_results
        ),
        "max_input_text_chars": max(
            int(sample["max_input_text_chars"]) for sample in measured_results
        ),
    }
    measured_results.clear()
    gc.collect()
    args.result_file.write_text(
        json.dumps(result, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    if sys.stdin.readline().strip() != "EXIT":
        raise RuntimeError("worker expected EXIT")
    connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

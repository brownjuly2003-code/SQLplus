from __future__ import annotations

import argparse
import json
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse


DATASET_SIZES = {100, 1000}
SORT_COLUMNS = {"id", "name", "value"}


def json_line(record: dict[str, Any]) -> bytes:
    return (
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def make_dataset(size: int) -> list[dict[str, int | str]]:
    return [
        {"id": index, "name": f"Row {index:04d}", "value": (index * 37) % 1000}
        for index in range(size)
    ]


def sort_dataset(
    rows: list[dict[str, int | str]], sort_model: list[dict[str, str]]
) -> None:
    rows.sort(key=lambda row: int(row["id"]))
    if not sort_model:
        return
    primary = sort_model[0]
    rows.sort(
        key=lambda row: row[primary["colId"]],
        reverse=primary["sort"] == "desc",
    )


def build_response(
    *,
    dataset_size: int,
    cap: int | None,
    offset: int,
    limit: int,
    sort_model: list[dict[str, str]],
    duration_ms: int,
) -> bytes:
    rows = make_dataset(dataset_size)
    sort_dataset(rows, sort_model)
    effective_end = dataset_size if cap is None else min(dataset_size, cap)
    page_rows = rows[offset : min(offset + limit, effective_end)]

    header = {
        "type": "header",
        "trace_id": str(uuid.uuid4()),
        "columns": [
            {
                "name": "id",
                "label": "ID",
                "pg_type": "int8",
                "wire_type": "integer",
                "format": None,
                "masked": False,
            },
            {
                "name": "name",
                "label": "Name",
                "pg_type": "text",
                "wire_type": "string",
                "format": None,
                "masked": False,
            },
            {
                "name": "value",
                "label": "Value",
                "pg_type": "int8",
                "wire_type": "integer",
                "format": None,
                "masked": False,
            },
        ],
        "page": {"offset": offset, "size": limit},
    }
    records = [json_line(header)]
    for row_index, row in enumerate(page_rows, start=offset):
        records.append(
            json_line(
                {
                    "type": "row",
                    "index": row_index,
                    "values": [row["id"], row["name"], row["value"]],
                    "links": [],
                    "truncated_cells": [],
                }
            )
        )

    page_end = offset + len(page_rows)
    hit_row_cap = cap is not None and cap < dataset_size and page_end >= cap
    if hit_row_cap:
        completeness = "truncated"
        reasons = ["row_cap"]
    elif page_end >= dataset_size:
        completeness = "complete" if page_rows else "complete_empty"
        reasons = []
    else:
        completeness = "truncated"
        reasons = ["page_size"]

    prefix = b"".join(records)
    byte_count = 0
    while True:
        trailer = {
            "type": "trailer",
            "completeness": completeness,
            "stats": {
                "duration_ms": duration_ms,
                "row_count": len(page_rows),
                "byte_count": byte_count,
            },
            "truncation_reasons": reasons,
            "error": None,
        }
        payload = prefix + json_line(trailer)
        measured_count = len(payload)
        if measured_count == byte_count:
            return payload
        byte_count = measured_count


class RunHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        started = time.perf_counter()
        parsed_url = urlparse(self.path)
        if parsed_url.path != "/api/rows":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        try:
            query = parse_qs(parsed_url.query, strict_parsing=True)
            dataset_size = int(query.get("dataset", ["1000"])[0])
            if dataset_size not in DATASET_SIZES:
                raise ValueError("dataset must be 100 or 1000")
            latency_ms = int(query.get("latency_ms", ["0"])[0])
            if not 0 <= latency_ms <= 5000:
                raise ValueError("latency_ms must be between 0 and 5000")
            cap_text = query.get("cap", [None])[0]
            cap = None if cap_text is None else int(cap_text)
            if cap is not None and not 1 <= cap <= dataset_size:
                raise ValueError("cap must be within the dataset")

            content_length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(content_length))
            if set(request) != {"offset", "limit", "sort"}:
                raise ValueError("body must contain offset, limit, and sort")
            offset = int(request["offset"])
            limit = int(request["limit"])
            sort_model = request["sort"]
            if offset < 0 or not 1 <= limit <= 100:
                raise ValueError("invalid offset or limit")
            if not isinstance(sort_model, list) or len(sort_model) > 1:
                raise ValueError("only one sort column is supported")
            for item in sort_model:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"colId", "sort"}
                    or item["colId"] not in SORT_COLUMNS
                    or item["sort"] not in {"asc", "desc"}
                ):
                    raise ValueError("invalid sort model")
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self.send_error(HTTPStatus.BAD_REQUEST, str(error))
            return

        if latency_ms:
            time.sleep(latency_ms / 1000)
        duration_ms = round((time.perf_counter() - started) * 1000)
        payload = build_response(
            dataset_size=dataset_size,
            cap=cap,
            offset=offset,
            limit=limit,
            sort_model=sort_model,
            duration_ms=duration_ms,
        )
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, format_string: str, *args: object) -> None:
        del format_string, args


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    arguments = parser.parse_args()
    server = ThreadingHTTPServer((arguments.host, arguments.port), RunHandler)
    server.daemon_threads = True
    print(f"READY http://{arguments.host}:{arguments.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()

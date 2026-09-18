"""Allowlisted structured JSON logs: one object per stdout line."""

from __future__ import annotations

import json
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from sqlplus import __version__

SERVICE_NAME = "sqlplus"

# docs/SECURITY.md §6.2 — field names only; values are still filtered.
ALLOWED_FIELDS = frozenset(
    {
        "timestamp",
        "severity",
        "service",
        "version",
        "trace_id",
        "route",
        "method",
        "status",
        "duration",
        "message_key",
        "count",
        "user_id",
        "report_id",
        "slug",
        "revision_id",
        "draft_id",
        "connection_id",
        "run_status",
        "error_class",
        "column_position",
        "column_name",
        "pg_type",
    }
)

_SCALAR = (str, int, float, bool)

_trace_id: ContextVar[str | None] = ContextVar("sqlplus_trace_id", default=None)
_logging_started = False


def configure_logging() -> None:
    """Mark structured logging as started. Call after settings load."""
    global _logging_started
    _logging_started = True


def bind_trace_id(trace_id: str) -> None:
    _trace_id.set(trace_id)


def reset_trace_id() -> None:
    _trace_id.set(None)


def _timestamp() -> str:
    now = datetime.now(timezone.utc)
    return f"{now.strftime('%Y-%m-%dT%H:%M:%S')}.{now.microsecond:06d}Z"


def emit(*, severity: str, message_key: str, **fields: Any) -> None:
    """Write one allowlisted JSON object to stdout. No-op before configure."""
    if not _logging_started:
        return
    record: dict[str, object] = {
        "timestamp": _timestamp(),
        "severity": severity,
        "service": SERVICE_NAME,
        "version": __version__,
        "message_key": message_key,
    }
    trace_id = fields.pop("trace_id", None) or _trace_id.get()
    if trace_id is not None:
        record["trace_id"] = trace_id
    for key, value in fields.items():
        if key not in ALLOWED_FIELDS or value is None:
            continue
        if not isinstance(value, _SCALAR):
            continue
        record[key] = value
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(line + "\n")
    sys.stdout.flush()

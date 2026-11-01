"""Assist-side run row creation, terminal ownership, and reaper CAS operations."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import UUID, uuid4

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from sqlplus.execution.budget import EffectiveBudget, InvalidRequest

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# EXEC_PIPELINE §11.3 `reaper_grace_ms`: a running run past deadline_at plus
# this grace has no live watcher left to finish it.
REAPER_GRACE = timedelta(milliseconds=5_000)
_FAILED_CLASSES = frozenset(
    {
        "invalid_parameter",
        "denied",
        "sql_rejected",
        "timeout",
        "byte_cap",
        "queue_timeout",
        "schema_drift",
        "draft_conflict",
        "connection",
        "driver",
    }
)


class _Cursor(Protocol):
    def fetchone(self) -> tuple[object, ...] | None: ...

    def fetchall(self) -> list[tuple[object, ...]]: ...


class AssistConnection(Protocol):
    def execute(self, query: str, params: tuple[object, ...] = ...) -> _Cursor: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class AssistUnavailable(RuntimeError):
    """The create path has no confirmed committed run row; S3b4 maps this to 503."""

    error_class = "service_unavailable"

    def __init__(self) -> None:
        super().__init__("assist unavailable")
        self.details: dict[str, str] = {"message_key": "run.service_unavailable"}


@dataclass(frozen=True, slots=True)
class RunCreate:
    user_id: int
    kind: str
    revision_id: int | None
    draft_id: int | None
    connection_id: int | None
    params_hash: str
    budget: EffectiveBudget | Mapping[str, object]
    sql_text: str
    trace_id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True, slots=True)
class RunRow:
    trace_id: UUID
    status: str
    started_at: datetime
    deadline_at: datetime
    sql_hash: str


@dataclass(frozen=True, slots=True)
class TerminalOutcome:
    status: str
    completeness: str | None
    error_class: str | None
    row_count: int = 0
    byte_count: int = 0
    duration_ms: int = 0
    schema_fingerprint_seen: str | None = None


def create_run(
    connection: AssistConnection,
    request: RunCreate,
    *,
    recovery_connection: Callable[[], AssistConnection] | None = None,
) -> RunRow:
    """Insert and confirm one `running` row, recovering a lost commit ACK by trace."""
    _require_idle_connection(connection)
    _validate_create(request)
    params = _create_params(request)
    try:
        row = connection.execute(_CREATE_SQL, params).fetchone()
        if row is None:
            raise RuntimeError("run insert returned no row")
        connection.commit()
        return _run_row(row)
    except Exception:  # noqa: BLE001
        _rollback_quietly(connection)
        recovered = _recover_run(recovery_connection, request.trace_id)
        if recovered is not None:
            return recovered
        raise AssistUnavailable() from None


async def create_run_async(
    connection: psycopg.AsyncConnection[object],
    request: RunCreate,
    *,
    recovery_connection: Callable[
        [], AbstractAsyncContextManager[psycopg.AsyncConnection[object]]
    ]
    | None = None,
) -> RunRow:
    """Async insert with one independent trace read after an uncertain commit."""
    _require_idle_connection(connection)
    _validate_create(request)
    params = _create_params(request)
    try:
        row = await (await connection.execute(_CREATE_SQL, params)).fetchone()
        if row is None:
            raise RuntimeError("run insert returned no row")
        await connection.commit()
        return _run_row(row)
    except Exception:  # noqa: BLE001
        try:
            await connection.rollback()
        except Exception:  # noqa: BLE001, S110
            pass
        if recovery_connection is not None:
            try:
                async with recovery_connection() as reader:
                    recovered = await (
                        await reader.execute(_READ_SQL, (request.trace_id,))
                    ).fetchone()
                    if recovered is not None:
                        return _run_row(recovered)
            except Exception:  # noqa: BLE001, S110
                pass
        raise AssistUnavailable() from None


def _create_params(request: RunCreate) -> tuple[object, ...]:
    budget = _budget_dict(request.budget)
    return (
        request.trace_id,
        request.user_id,
        request.revision_id,
        request.draft_id,
        request.connection_id,
        request.kind,
        request.params_hash,
        Jsonb(budget),
        budget["overall_timeout_ms"],
        hashlib.sha256(request.sql_text.encode("utf-8")).hexdigest(),
    )


def finish_run(
    connection: AssistConnection, trace_id: UUID, outcome: TerminalOutcome
) -> tuple[UUID, str, str | None] | None:
    """Write one legal terminal outcome; a zero-row return means its race was lost."""
    _validate_outcome(outcome)
    row = connection.execute(
        _FINISH_SQL,
        _finish_params(outcome, trace_id),
    ).fetchone()
    connection.commit()
    if row is None:
        return None
    return UUID(str(row[0])), str(row[1]), None if row[2] is None else str(row[2])


async def finish_run_async(
    connection: psycopg.AsyncConnection[object],
    trace_id: UUID,
    outcome: TerminalOutcome,
    *,
    commit: bool = True,
) -> tuple[UUID, str, str | None] | None:
    """Async counterpart of the same conditional terminal write."""
    _validate_outcome(outcome)
    row = await (
        await connection.execute(_FINISH_SQL, _finish_params(outcome, trace_id))
    ).fetchone()
    if commit:
        await connection.commit()
    if row is None:
        return None
    return UUID(str(row[0])), str(row[1]), None if row[2] is None else str(row[2])


async def read_terminal_async(
    connection: psycopg.AsyncConnection[object], trace_id: UUID
) -> tuple[str, str | None] | None:
    row = await (
        await connection.execute(
            "SELECT status, error_class FROM run WHERE trace_id = %s", (trace_id,)
        )
    ).fetchone()
    return (
        None if row is None else (str(row[0]), None if row[1] is None else str(row[1]))
    )


def _finish_params(outcome: TerminalOutcome, trace_id: UUID) -> tuple[object, ...]:
    return (
        outcome.status,
        outcome.completeness,
        outcome.row_count,
        outcome.byte_count,
        outcome.duration_ms,
        outcome.error_class,
        outcome.schema_fingerprint_seen,
        trace_id,
    )


def reap_runs(
    connection: AssistConnection, *, cutoff: datetime | None = None
) -> list[UUID]:
    """Abort only expired running rows using one stable database-derived cutoff."""
    if cutoff is None:
        now_row = connection.execute("SELECT clock_timestamp()").fetchone()
        if now_row is None or not isinstance(now_row[0], datetime):
            raise AssistUnavailable()
        # In UTC: psycopg returns the session TimeZone, and five seconds
        # back on that wall clock can land in the hour a DST change skips.
        cutoff = now_row[0].astimezone(timezone.utc) - REAPER_GRACE
    rows = connection.execute(_REAPER_SQL, (cutoff,)).fetchall()
    connection.commit()
    return [UUID(str(row[0])) for row in rows]


def _validate_create(request: RunCreate) -> None:
    if not _HASH_RE.fullmatch(request.params_hash) or type(request.sql_text) is not str:
        raise InvalidRequest()
    target_is_valid = (
        request.kind == "preview"
        and request.draft_id is not None
        and request.revision_id is None
        and request.connection_id is not None
    ) or (
        request.kind in {"view", "drill", "export"}
        and request.revision_id is not None
        and request.draft_id is None
        and request.connection_id is not None
    )
    if not target_is_valid:
        raise InvalidRequest()


def _budget_dict(value: EffectiveBudget | Mapping[str, object]) -> dict[str, object]:
    budget = value.as_dict() if isinstance(value, EffectiveBudget) else dict(value)
    timeout = budget.get("overall_timeout_ms")
    if type(timeout) is not int or timeout <= 0:
        raise InvalidRequest()
    return budget


def _validate_outcome(outcome: TerminalOutcome) -> None:
    if type(outcome.row_count) is not int or outcome.row_count < 0:
        raise InvalidRequest()
    if type(outcome.byte_count) is not int or outcome.byte_count < 0:
        raise InvalidRequest()
    if type(outcome.duration_ms) is not int or outcome.duration_ms < 0:
        raise InvalidRequest()
    if outcome.status == "succeeded":
        if outcome.completeness not in {"complete", "complete_empty", "truncated"}:
            raise InvalidRequest()
        if outcome.error_class is not None:
            raise InvalidRequest()
        return
    if outcome.status == "failed":
        if (
            outcome.completeness is not None
            or outcome.error_class not in _FAILED_CLASSES
        ):
            raise InvalidRequest()
        return
    if outcome.status == "cancelled":
        if outcome.completeness is None and outcome.error_class == "cancelled":
            return
        raise InvalidRequest()
    if (
        outcome.status == "aborted"
        and outcome.completeness is None
        and outcome.error_class == "deadline_reaper"
    ):
        return
    raise InvalidRequest()


def _rollback_quietly(connection: AssistConnection) -> None:
    try:
        connection.rollback()
    except Exception:  # noqa: BLE001, S110
        pass


def _require_idle_connection(connection: AssistConnection) -> None:
    """Reject caller-owned transactions before an INSERT can become unconfirmed."""
    try:
        transaction_status = connection.info.transaction_status  # type: ignore[attr-defined]
    except AttributeError:
        return
    if (
        getattr(connection, "closed", False)
        or getattr(connection, "broken", False)
        or transaction_status == TransactionStatus.UNKNOWN
    ):
        raise AssistUnavailable()
    if transaction_status != TransactionStatus.IDLE:
        raise psycopg.ProgrammingError("create_run requires an idle assist connection")


def _recover_run(
    recovery_connection: Callable[[], AssistConnection] | None, trace_id: UUID
) -> RunRow | None:
    """Confirm a lost commit acknowledgement only through a separate supplied handle."""
    if recovery_connection is None:
        return None
    try:
        return _read_by_trace(recovery_connection(), trace_id)
    except Exception:  # noqa: BLE001
        return None


def _read_by_trace(connection: AssistConnection, trace_id: UUID) -> RunRow | None:
    try:
        row = connection.execute(_READ_SQL, (trace_id,)).fetchone()
    except Exception:  # noqa: BLE001
        return None
    return None if row is None else _run_row(row)


def _run_row(row: tuple[object, ...]) -> RunRow:
    if (
        not isinstance(row[1], str)
        or not isinstance(row[2], datetime)
        or not isinstance(row[3], datetime)
    ):
        raise AssistUnavailable()
    return RunRow(UUID(str(row[0])), row[1], row[2], row[3], str(row[4]))


_CREATE_SQL = """
WITH run_clock AS MATERIALIZED (
    SELECT clock_timestamp() AS started_at
)
INSERT INTO run (
    trace_id, user_id, revision_id, draft_id, connection_id, kind, params_hash,
    budget, status, completeness, started_at, deadline_at, error_class, sql_hash
)
SELECT
    %s, %s, %s, %s, %s, %s, %s, %s, 'running', NULL, run_clock.started_at,
    run_clock.started_at + %s * interval '1 millisecond', NULL, %s
FROM run_clock
RETURNING trace_id, status, started_at, deadline_at, sql_hash
"""

_READ_SQL = """
SELECT trace_id, status, started_at, deadline_at, sql_hash
FROM run
WHERE trace_id = %s
"""

_FINISH_SQL = """
UPDATE run
SET
    status = %s,
    completeness = %s,
    finished_at = clock_timestamp(),
    row_count = %s,
    byte_count = %s,
    duration_ms = %s,
    error_class = %s,
    schema_fingerprint_seen = %s
WHERE trace_id = %s
  AND status = 'running'
RETURNING trace_id, status, completeness
"""

_REAPER_SQL = """
UPDATE run
SET
    status = 'aborted',
    completeness = NULL,
    finished_at = statement_timestamp(),
    duration_ms = (extract(epoch FROM statement_timestamp() - started_at) * 1000)::bigint,
    error_class = 'deadline_reaper'
WHERE status = 'running'
  AND deadline_at < %s::timestamptz
RETURNING trace_id
"""

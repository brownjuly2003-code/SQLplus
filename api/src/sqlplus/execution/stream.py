"""Bounded NDJSON and CSV service streams over an already committed run row."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from time import monotonic
from typing import Protocol, Self
from uuid import UUID

import psycopg

from sqlplus.asyncutil import shield_cleanup, start_cleanup
from sqlplus.execution.admission import _ERRORS, AdmissionQueue, StreamError
from sqlplus.execution.budget import EffectiveBudget
from sqlplus.execution.runs import (
    RunRow,
    TerminalOutcome,
    finish_run_async,
    read_terminal_async,
)
from sqlplus.execution.sorting import RunSortItem
from sqlplus.execution.target import (
    CanonicalDescriptor,
    OutputColumn,
    ResultColumn,
    TargetExecutionError,
    build_data_wrapper,
    compare_schema_fingerprint,
    describe_query_async,
    lower_statement_timeout_async,
    open_data_cursor_async,
    target_error,
    target_transaction_async,
)
from sqlplus.execution.watch import RunWatcher

_MARKER = "…[truncated]"
_MARKER_BYTES = len(_MARKER.encode("utf-8"))
_REASONS = ("page_size", "row_cap", "byte_cap", "cell_cap")
_NO_TRAILER = object()
_TEXT_FAMILY = frozenset({"text", "varchar", "json", "jsonb"})
_CSV_BOM = b"\xef\xbb\xbf"
_CSV_FORMULA = ("=", "+", "-", "@")
# Excel splits a CSV on the list separator of the locale (`;` in ru-RU) and its
# text import on TAB; the cell it starts after one of them, or after CR or LF,
# ignores the quotes inside and drops a leading one. A formula prefix there,
# past any quotes, is guarded as at the field start.
_CSV_SPLIT_FORMULA = re.compile(r'[;\t\r\n]"*(?=[=+\-@])')
_CSV_QUOTED = re.compile('[",\r\n]')
_CSV_CHUNK_BYTES = 64 * 1024


class PreviewHandler(Protocol):
    async def before_header(
        self,
        descriptor: CanonicalDescriptor,
        target: psycopg.AsyncConnection[object],
        bind_sql: str,
        bound_values: Mapping[str, object],
        normalized_sort: Sequence[RunSortItem],
        budget: EffectiveBudget,
    ) -> tuple[Sequence[OutputColumn], Mapping[str, tuple[str, object]], list[str]]: ...

    async def finish_success(
        self,
        connection: psycopg.AsyncConnection[object],
        trace_id: UUID,
        outcome: TerminalOutcome,
    ) -> tuple[tuple[UUID, str, str | None] | None, StreamError | None]: ...


_WIRE = {
    "smallint": "integer",
    "integer": "integer",
    "bigint": "integer-string",
    "numeric": "decimal-string",
    "real": "number",
    "double precision": "number",
    "boolean": "boolean",
    "text": "string",
    "varchar": "string",
    "date": "date",
    "timestamp": "timestamp",
    "timestamptz": "timestamptz",
    "uuid": "uuid",
    "bytea": "base64",
    "json": "json-text",
    "jsonb": "json-text",
}


@dataclass(frozen=True, slots=True)
class StreamColumn:
    name: str
    label: str
    pg_type: str
    wire_type: str
    format: object
    masked: bool


@dataclass(frozen=True, slots=True)
class RowLink:
    """One immutable `revision_link` the principal may follow from a revision.

    `mapping` holds (target parameter, source column) pairs.
    """

    link_id: int
    trigger_column: str
    label: str
    target_slug: str
    mapping: tuple[tuple[str, str], ...]
    target_report_id: int
    target_param_contract_hash: str


@dataclass(frozen=True, slots=True)
class _BoundLink:
    link: RowLink
    trigger: int
    sources: tuple[tuple[str, int], ...]


def _bind_links(
    links: Sequence[RowLink], columns: Sequence[ResultColumn]
) -> tuple[_BoundLink, ...]:
    """Header positions of each link's columns; a masked or absent one drops it."""
    positions = {
        column.name: index for index, column in enumerate(columns) if not column.masked
    }
    bound: list[_BoundLink] = []
    for link in links:
        trigger = positions.get(link.trigger_column)
        sources = [
            (parameter, positions.get(column)) for parameter, column in link.mapping
        ]
        if trigger is None or any(index is None for _, index in sources):
            continue
        bound.append(_BoundLink(link, trigger, tuple(sources)))
    return tuple(bound)


def wire_type(pg_type: str) -> str:
    return (
        f"array<{wire_type(pg_type[:-2])}>"
        if pg_type.endswith("[]")
        else _WIRE[pg_type]
    )


def encode_record(value: Mapping[str, object]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def _string_cap(value: str, cap: int) -> tuple[str, bool]:
    used = 0
    prefix: list[str] = []
    for char in value:
        size = len(char.encode("utf-8"))
        if used + size > cap:
            if cap < _MARKER_BYTES:
                raise StreamError("driver")
            kept = 0
            clipped: list[str] = []
            for prior in prefix:
                size = len(prior.encode("utf-8"))
                if kept + size > cap - _MARKER_BYTES:
                    break
                clipped.append(prior)
                kept += size
            return "".join(clipped) + _MARKER, True
        prefix.append(char)
        used += size
    return value, False


def _normalize_array(value: object, element_type: str) -> object:
    if isinstance(value, list):
        return [_normalize_array(item, element_type) for item in value]
    if value is None:
        return None
    if element_type == "bytea":
        if not isinstance(value, str) or not value.startswith("\\x"):
            raise ValueError
        return base64.b64encode(bytes.fromhex(value[2:])).decode("ascii")
    return _normalize(value, element_type)


def _normalize(value: object, pg_type: str) -> object:
    if value is None:
        return None
    if pg_type.endswith("[]"):
        if not isinstance(value, str):
            raise ValueError
        return _normalize_array(json.loads(value, parse_float=Decimal), pg_type[:-2])
    if pg_type in {"text", "varchar", "json", "jsonb", "bytea"}:
        if not isinstance(value, str):
            raise ValueError
        return value
    if pg_type in {"smallint", "integer"}:
        if type(value) is not int:
            raise ValueError
        return value
    if pg_type == "bigint":
        if type(value) is not int:
            raise ValueError
        return str(value)
    if pg_type == "numeric":
        if type(value) is int:
            value = Decimal(value)
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError
        return format(value, "f")
    if pg_type in {"real", "double precision"}:
        if type(value) not in {float, int, Decimal} or not math.isfinite(value):
            raise ValueError
        return float(value)
    if pg_type == "boolean":
        if type(value) is not bool:
            raise ValueError
        return value
    if pg_type == "date":
        if isinstance(value, str):
            value = date.fromisoformat(value)
        if type(value) is not date:
            raise ValueError
        return value.isoformat()
    if pg_type in {"timestamp", "timestamptz"}:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime):
            raise ValueError
        if pg_type == "timestamp":
            if value.tzinfo is not None:
                raise ValueError
            return value.strftime("%Y-%m-%dT%H:%M:%S.%f")
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if pg_type == "uuid":
        return str(UUID(str(value)))
    raise ValueError


def serialize_row(
    row: Sequence[object], columns: Sequence[ResultColumn], cell_cap: int
) -> tuple[list[object], list[int]]:
    if len(row) != len(columns):
        raise StreamError("driver")
    values: list[object] = []
    truncated: list[int] = []
    try:
        for index, (raw, column) in enumerate(zip(row, columns, strict=True)):
            if column.masked:
                values.append("***")
                continue
            if (
                column.pg_type.endswith("[]")
                and isinstance(raw, str)
                and len(raw.encode("utf-8")) > cell_cap
            ):
                if cell_cap < _MARKER_BYTES:
                    raise ValueError
                values.append(_MARKER)
                truncated.append(index)
                continue
            normalized = _normalize(raw, column.pg_type)
            if normalized is None:
                values.append(None)
                continue
            if isinstance(normalized, str):
                if column.pg_type not in {"text", "varchar", "json", "jsonb"}:
                    if len(normalized.encode("utf-8")) > cell_cap:
                        if cell_cap < _MARKER_BYTES:
                            raise ValueError
                        normalized = _MARKER
                        truncated.append(index)
                else:
                    normalized, clipped = _string_cap(normalized, cell_cap)
                    if clipped:
                        truncated.append(index)
            elif len(encode_record({"v": normalized})) - len(b'{"v":}\n') > cell_cap:
                if cell_cap < _MARKER_BYTES:
                    raise ValueError
                normalized = _MARKER
                truncated.append(index)
            values.append(normalized)
    except (ValueError, TypeError, OverflowError, UnicodeError):
        raise StreamError("driver") from None
    return values, truncated


@dataclass(frozen=True, slots=True)
class CsvOptions:
    """Request options of one CSV export."""

    bom: bool = False


def _csv_text(value: object, pg_type: str) -> str | None:
    """Type-specific CSV text of one unmasked value; NULL stays None.

    The export wrapper already sent an array as PostgreSQL text and `bytea`
    as the hex form; every other type goes through the NDJSON normalization.
    """
    if value is None:
        return None
    if pg_type.endswith("[]") or pg_type == "bytea":
        if not isinstance(value, str):
            raise ValueError
        return value
    normalized = _normalize(value, pg_type)
    if isinstance(normalized, bool):
        return "true" if normalized else "false"
    if isinstance(normalized, float):
        return repr(normalized)
    return str(normalized)


def _csv_field(text: str, cell_cap: int, text_family: bool) -> tuple[str, bool]:
    """Formula guard, cell cap, then quoting: the apostrophes count in the cap."""
    if text.startswith(_CSV_FORMULA):
        text = "'" + text
    # The `in` scans are what keeps the common field off the slower regex.
    if ";" in text or "\t" in text or "\r" in text or "\n" in text:
        text = _CSV_SPLIT_FORMULA.sub("\\g<0>'", text)
    clipped = len(text.encode("utf-8")) > cell_cap
    if clipped:
        if cell_cap < _MARKER_BYTES:
            raise ValueError
        text = _string_cap(text, cell_cap)[0] if text_family else _MARKER
    if not text or _CSV_QUOTED.search(text):
        # An empty string is quoted, so that only NULL is an empty field.
        text = '"' + text.replace('"', '""') + '"'
    return text, clipped


def _csv_line(fields: Sequence[str]) -> bytes:
    # A lone NULL would be a blank line, which CSV readers skip as no record.
    return ((",".join(fields) or '""') + "\r\n").encode("utf-8")


def csv_header(labels: Sequence[str], cell_cap: int, bom: bool) -> bytes:
    """The header record after an optional BOM; a label is not a trusted text."""
    try:
        fields = [_csv_field(label, cell_cap, True)[0] for label in labels]
        return (_CSV_BOM if bom else b"") + _csv_line(fields)
    except (ValueError, TypeError, UnicodeError):
        raise StreamError("driver") from None


def csv_record(
    row: Sequence[object], columns: Sequence[ResultColumn], cell_cap: int
) -> tuple[bytes, list[int]]:
    """One CRLF-terminated data record and the positions of its clipped cells.

    Field order: disclosure mask, type text, formula guard, cell cap, quoting.
    """
    if len(row) != len(columns):
        raise StreamError("driver")
    fields: list[str] = []
    truncated: list[int] = []
    try:
        for index, (raw, column) in enumerate(zip(row, columns, strict=True)):
            if column.masked:
                fields.append("***")
                continue
            text = _csv_text(raw, column.pg_type)
            if text is None:
                fields.append("")
                continue
            field, clipped = _csv_field(text, cell_cap, column.pg_type in _TEXT_FAMILY)
            if clipped:
                truncated.append(index)
            fields.append(field)
        return _csv_line(fields), truncated
    except (ValueError, TypeError, OverflowError, UnicodeError):
        raise StreamError("driver") from None


def _trailer(
    completeness: str | None,
    duration_ms: int,
    row_count: int,
    byte_count: int,
    reasons: Sequence[str],
    error: StreamError | None,
) -> dict[str, object]:
    return {
        "type": "trailer",
        "completeness": completeness,
        "stats": {
            "duration_ms": duration_ms,
            "row_count": row_count,
            "byte_count": byte_count,
        },
        "truncation_reasons": list(reasons),
        "error": None if error is None else error.as_dict(),
    }


def trailer_reserve(budget: EffectiveBudget) -> int:
    duration = 2**63 - 1
    maximum = max(
        len(
            encode_record(
                _trailer(
                    "truncated",
                    duration,
                    budget.result_cap,
                    budget.byte_cap,
                    _REASONS,
                    None,
                )
            )
        ),
        *(
            len(
                encode_record(
                    _trailer(
                        None,
                        duration,
                        budget.result_cap,
                        budget.byte_cap,
                        (),
                        StreamError(key),
                    )
                )
            )
            for key in _ERRORS
        ),
    )
    return maximum


class RunStream:
    """Consume with ``async with stream`` or ``finally: await stream.aclose()``.

    Breaking out of ``async for`` alone does not close an iterator.
    """

    # Rows are sent one record at a time; a subclass may batch them.
    _chunk_bytes = 0

    def __init__(
        self,
        *,
        run: RunRow,
        budget: EffectiveBudget,
        assist_pool: object,
        stack: AsyncExitStack,
        cursor: object,
        target: psycopg.AsyncConnection[object] | None = None,
        columns: Sequence[ResultColumn],
        header: bytes,
        deadline: float,
        started: float,
        watcher: RunWatcher | None = None,
        preview_handler: PreviewHandler | None = None,
        links: Sequence[_BoundLink] = (),
        prefetched: Sequence[Sequence[object]] | None = None,
    ) -> None:
        self.run = run
        self.budget = budget
        self.assist_pool = assist_pool
        self._stack = stack
        self._cursor = cursor
        self._target = target
        self.columns = tuple(columns)
        self._links = tuple(links)
        self.header = header
        self.deadline = deadline
        self.started = started
        self.watcher = watcher
        self.preview_handler = preview_handler
        # Rows a preflight already took from the cursor: an empty sequence
        # means the source has none, None means nothing was fetched yet.
        self._prefetched = None if prefetched is None else list(prefetched)
        self._iterator = self._records()
        self._closed = False
        self._terminal = False
        self._sent_count = 0
        self._sent_bytes = 0
        self._stack_close_task: asyncio.Task[None] | None = None

    def __aiter__(self) -> RunStream:
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, *_exc: object) -> None:
        if isinstance(exc_type, type) and issubclass(exc_type, asyncio.CancelledError):
            self._terminal = True
        await self.aclose()

    async def __anext__(self) -> bytes:
        if self._closed:
            raise StopAsyncIteration
        return await self._iterator.__anext__()

    async def aclose(self) -> None:
        if self._closed:
            return
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            self._terminal = True
        self._closed = True
        await shield_cleanup(self._cleanup())

    async def _close_stack(self) -> None:
        if self._stack_close_task is None:
            self._stack_close_task = start_cleanup(self._stack.aclose())
        await asyncio.shield(self._stack_close_task)

    async def _cleanup(self) -> None:
        try:
            await self._close_stack()
        finally:
            if not self._terminal:
                await self._finish(
                    StreamError(
                        self.watcher.error_class("cancelled")
                        if self.watcher is not None
                        else "cancelled"
                    ),
                    self._sent_count,
                    self._sent_bytes,
                )

    async def _finish(
        self,
        error: StreamError | None,
        count: int,
        byte_count: int,
        completeness: str | None = None,
        seen: str | None = None,
    ) -> StreamError | None | object:
        self._terminal = True
        if self.watcher is not None and self.watcher.cause is not None:
            error = StreamError(
                self.watcher.error_class(
                    error.error_class if error is not None else "cancelled"
                )
            )
        status = (
            "succeeded"
            if error is None
            else ("cancelled" if error.error_class == "cancelled" else "failed")
        )
        outcome = TerminalOutcome(
            status,
            completeness if error is None else None,
            None if error is None else error.error_class,
            count,
            byte_count,
            max(0, int((monotonic() - self.started) * 1000)),
            seen,
        )
        try:
            async with self.assist_pool.connection() as connection:
                if error is None and self.preview_handler is not None:
                    result, error = await self.preview_handler.finish_success(
                        connection, self.run.trace_id, outcome
                    )
                else:
                    result = await finish_run_async(
                        connection, self.run.trace_id, outcome
                    )
                if result is None:
                    stored = await read_terminal_async(connection, self.run.trace_id)
                    if stored is None or stored[1] is None:
                        return _NO_TRAILER
                    return StreamError(stored[1])
        except Exception:  # noqa: BLE001
            return _NO_TRAILER
        return error

    def _row_links(
        self, values: Sequence[object], truncated: Sequence[int]
    ) -> list[dict[str, object]]:
        """Descriptors of one row: a NULL trigger or a clipped cell drops the link."""
        descriptors: list[dict[str, object]] = []
        for bound in self._links:
            if values[bound.trigger] is None or bound.trigger in truncated:
                continue
            if any(index in truncated for _, index in bound.sources):
                continue
            descriptors.append(
                {
                    "revision_link_id": str(bound.link.link_id),
                    "trigger_column": bound.link.trigger_column,
                    "label": bound.link.label,
                    "target_slug": bound.link.target_slug,
                    "params": {
                        parameter: values[index] for parameter, index in bound.sources
                    },
                }
            )
        return descriptors

    def _reserve(self) -> int:
        """Bytes of `byte_cap` kept for what follows the last row."""
        return trailer_reserve(self.budget)

    def _row_record(
        self, row: Sequence[object], count: int
    ) -> tuple[bytes, Sequence[int]]:
        """One row as body bytes, and the positions of its clipped cells."""
        values, cells = serialize_row(row, self.columns, self.budget.cell_cap)
        record = encode_record(
            {
                "type": "row",
                "index": self.budget.offset + count,
                "values": values,
                "links": self._row_links(values, cells),
                "truncated_cells": cells,
            }
        )
        return record, cells

    def _trailer_record(
        self,
        completeness: str | None,
        count: int,
        byte_count: int,
        reasons: Sequence[str],
        error: StreamError | None,
    ) -> bytes | None:
        return encode_record(
            _trailer(
                completeness,
                max(0, int((monotonic() - self.started) * 1000)),
                count,
                byte_count,
                reasons,
                error,
            )
        )

    async def _records(self) -> AsyncIterator[bytes]:
        count = 0
        byte_count = len(self.header)
        reasons: set[str] = set()
        reserve = self._reserve()
        buffered: list[Sequence[object]] = list(self._prefetched or ())
        exhausted = self._prefetched is not None and not buffered
        # Serialized rows not yet handed to the response; the sent counters
        # move only when a chunk goes out.
        pending: list[bytes] = []
        pending_bytes = 0
        try:
            self._sent_bytes = len(self.header)
            yield self.header
            while True:
                if monotonic() >= self.deadline:
                    raise StreamError("timeout")
                if not buffered and not exhausted:
                    try:
                        if self._target is not None:
                            await lower_statement_timeout_async(
                                self._target, self.budget, self.deadline
                            )
                        buffered = list(
                            await self._cursor.fetchmany(
                                min(500, self.budget.query_limit - count)
                            )
                        )
                    except psycopg.Error as error:
                        mapped = target_error(error, self._target)
                        raise StreamError(
                            self.watcher.error_class(mapped.error_class)
                            if self.watcher is not None
                            else mapped.error_class
                        ) from None
                    exhausted = not buffered
                if exhausted:
                    break
                row = buffered.pop(0)
                if count >= self.budget.result_cap:
                    reasons.add(
                        "row_cap"
                        if self.budget.result_cap == self.budget.remaining_row_cap
                        else "page_size"
                    )
                    break
                record, cells = self._row_record(row, count)
                if byte_count + len(record) + reserve > self.budget.byte_cap:
                    if count == 0:
                        raise StreamError("byte_cap")
                    reasons.add("byte_cap")
                    break
                if cells:
                    reasons.add("cell_cap")
                count += 1
                byte_count += len(record)
                pending.append(record)
                pending_bytes += len(record)
                if not buffered or pending_bytes >= self._chunk_bytes:
                    self._sent_count = count
                    self._sent_bytes = byte_count
                    yield b"".join(pending)
                    pending.clear()
                    pending_bytes = 0
            if pending:
                self._sent_count = count
                self._sent_bytes = byte_count
                yield b"".join(pending)
                pending.clear()
            completeness = (
                "truncated" if reasons else ("complete" if count else "complete_empty")
            )
            await self._close_stack()
            self._closed = True
            winning_error = await self._finish(None, count, byte_count, completeness)
            trailer = None
            if winning_error is None:
                trailer = self._trailer_record(
                    completeness,
                    count,
                    byte_count,
                    [reason for reason in _REASONS if reason in reasons],
                    None,
                )
            elif isinstance(winning_error, StreamError):
                trailer = self._trailer_record(
                    None, count, byte_count, (), winning_error
                )
            if trailer is not None:
                yield trailer
        except asyncio.CancelledError:
            # The canceller owns the terminal cause; the reaper handles orphaned rows.
            self._terminal = True
            raise
        except Exception as raw:  # noqa: BLE001
            error = (
                raw
                if isinstance(raw, StreamError)
                else StreamError(raw.error_class, raw.message_key)
                if isinstance(raw, TargetExecutionError)
                else StreamError("driver")
            )
            if self.watcher is not None and self.watcher.cause is not None:
                error = StreamError(self.watcher.error_class(error.error_class))
            try:
                await self._close_stack()
            except Exception:  # noqa: BLE001, S110
                pass
            self._closed = True
            # Rows still pending were never sent and are not counted.
            count, byte_count = self._sent_count, self._sent_bytes
            winning_error = await self._finish(error, count, byte_count)
            if isinstance(winning_error, StreamError):
                trailer = self._trailer_record(
                    None, count, byte_count, (), winning_error
                )
                if trailer is not None:
                    yield trailer
        finally:
            await self.aclose()


class CsvStream(RunStream):
    """The export body: CSV records in chunks of one fetch, and no trailer.

    The outcome of the run is read from `GET /runs/{trace_id}`; a stream that
    fails after its first byte leaves an incomplete file.
    """

    _chunk_bytes = _CSV_CHUNK_BYTES

    def _reserve(self) -> int:
        return 0

    def _row_record(
        self, row: Sequence[object], count: int
    ) -> tuple[bytes, Sequence[int]]:
        return csv_record(row, self.columns, self.budget.cell_cap)

    def _trailer_record(
        self,
        completeness: str | None,
        count: int,
        byte_count: int,
        reasons: Sequence[str],
        error: StreamError | None,
    ) -> None:
        return None


async def open_run_stream(
    *,
    run: RunRow,
    committed_monotonic: float,
    user_id: int,
    connection_id: int,
    registry: object,
    load_row: object,
    admission: AdmissionQueue,
    assist_pool: object,
    bind_sql: str,
    bound_values: Mapping[str, object],
    expected_fingerprint: str | None,
    output_columns: Sequence[OutputColumn],
    normalized_sort: Sequence[RunSortItem],
    budget: EffectiveBudget,
    can_view_pii: bool = False,
    labels: Mapping[str, tuple[str, object]] | None = None,
    watcher: RunWatcher | None = None,
    preview_handler: PreviewHandler | None = None,
    links: Sequence[RowLink] = (),
    csv: CsvOptions | None = None,
) -> RunStream:
    """Open the target cursor and return the body stream of one committed run.

    With `csv` the body is a CSV export. Its byte-cap preflight runs here,
    before any byte of the response: the header and at most one data row are
    serialized by the code of the stream itself.
    """
    started = committed_monotonic
    deadline = started + (run.deadline_at - run.started_at).total_seconds()
    stack = AsyncExitStack()
    seen = None
    try:
        target = await stack.enter_async_context(
            admission.lease(
                registry,
                user_id,
                connection_id,
                load_row,
                budget,
                deadline=deadline,
                on_wait=watcher.waiting if watcher is not None else None,
                on_lease=watcher.leased if watcher is not None else None,
                on_release=watcher.released if watcher is not None else None,
                cancel_lock=watcher.cancel_lock if watcher is not None else None,
            )
        )
        remaining = max(1, int((deadline - monotonic()) * 1000))
        if monotonic() >= deadline:
            raise StreamError("timeout")
        await stack.enter_async_context(
            target_transaction_async(
                target,
                budget,
                run.trace_id,
                statement_timeout_ms=min(budget.timeout_ms, remaining),
            )
        )
        descriptor = await describe_query_async(target, bind_sql, bound_values)
        if preview_handler is not None:
            output_columns, labels, warnings = await preview_handler.before_header(
                descriptor, target, bind_sql, bound_values, normalized_sort, budget
            )
        else:
            comparison = compare_schema_fingerprint(descriptor, expected_fingerprint)
            if not comparison.matches:
                seen = comparison.fingerprint
                raise StreamError("schema_drift")
        wrapper = build_data_wrapper(
            bind_sql,
            descriptor,
            output_columns,
            normalized_sort,
            budget,
            can_view_pii=can_view_pii,
            bound_values=bound_values,
            csv_text=csv is not None,
        )
        await lower_statement_timeout_async(target, budget, deadline)
        cursor = await open_data_cursor_async(target, run.trace_id, wrapper)
        stack.push_async_callback(cursor.close)
        if csv is not None:
            header = csv_header(
                [
                    (labels or {}).get(column.name, (column.name, None))[0]
                    for column in wrapper.columns
                ],
                budget.cell_cap,
                csv.bom,
            )
            if len(header) > budget.byte_cap:
                raise StreamError("byte_cap")
            try:
                first = list(await cursor.fetchmany(1))
            except psycopg.Error as error:
                raise target_error(error, target) from None
            if first:
                record, _ = csv_record(first[0], wrapper.columns, budget.cell_cap)
                if len(header) + len(record) > budget.byte_cap:
                    raise StreamError("byte_cap")
            stream: RunStream = CsvStream(
                run=run,
                budget=budget,
                assist_pool=assist_pool,
                stack=stack,
                cursor=cursor,
                target=target,
                columns=wrapper.columns,
                header=header,
                deadline=deadline,
                started=started,
                watcher=watcher,
                prefetched=first,
            )
            if watcher is not None:
                watcher.bind_stream(stream)
            return stream
        columns = [
            StreamColumn(
                column.name,
                (labels or {}).get(column.name, (column.name, None))[0],
                column.pg_type,
                wire_type(column.pg_type),
                (labels or {}).get(column.name, (column.name, None))[1],
                column.masked,
            )
            for column in wrapper.columns
        ]
        header_record = {
            "type": "header",
            "trace_id": str(run.trace_id),
            "columns": [
                {
                    "name": c.name,
                    "label": c.label,
                    "pg_type": c.pg_type,
                    "wire_type": c.wire_type,
                    "format": c.format,
                    "masked": c.masked,
                }
                for c in columns
            ],
            "page": {"offset": budget.offset, "size": budget.result_cap},
        }
        if preview_handler is not None:
            header_record["warnings"] = warnings
        header = encode_record(header_record)
        if len(header) + trailer_reserve(budget) > budget.byte_cap:
            raise StreamError("byte_cap")
        stream = RunStream(
            run=run,
            budget=budget,
            assist_pool=assist_pool,
            stack=stack,
            cursor=cursor,
            target=target,
            columns=wrapper.columns,
            header=header,
            deadline=deadline,
            started=started,
            watcher=watcher,
            preview_handler=preview_handler,
            links=_bind_links(links, wrapper.columns),
        )
        if watcher is not None:
            watcher.bind_stream(stream)
        return stream
    except BaseException as raw:
        try:
            await shield_cleanup(stack.aclose())
        except Exception:  # noqa: BLE001, S110
            pass
        if isinstance(raw, asyncio.CancelledError):
            raise
        if not isinstance(raw, Exception):
            raise
        error = (
            raw
            if isinstance(raw, StreamError)
            else (
                StreamError(raw.error_class, raw.message_key)
                if isinstance(raw, TargetExecutionError)
                else StreamError("driver")
            )
        )
        if watcher is not None and watcher.cause is not None:
            error = StreamError(watcher.error_class(error.error_class))
        try:
            async with assist_pool.connection() as connection:
                await finish_run_async(
                    connection,
                    run.trace_id,
                    TerminalOutcome(
                        "cancelled" if error.error_class == "cancelled" else "failed",
                        None,
                        error.error_class,
                        duration_ms=max(0, int((monotonic() - started) * 1000)),
                        schema_fingerprint_seen=seen,
                    ),
                )
        except Exception:  # noqa: BLE001, S110
            pass
        raise error from None

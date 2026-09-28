"""S3b3 service admission and NDJSON serialization controls."""

from __future__ import annotations

import asyncio
import json
import os
import selectors
import statistics
import threading
import time
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from time import monotonic
from types import SimpleNamespace
from uuid import UUID

import anyio
import psutil
import psycopg
import pytest
from conftest import SENTINEL_SECRET_KEY
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_execution_s3b1 import _run_create, _seed_run_fk_rows
from test_targets_s2c2 import _northwind_password, _row

from sqlplus.execution import RunRow, TerminalOutcome, create_run, resolve_budget
from sqlplus.execution.admission import AdmissionQueue, StreamError
from sqlplus.execution.runs import finish_run_async
from sqlplus.execution.stream import (
    RunStream,
    encode_record,
    open_run_stream,
    serialize_row,
    trailer_reserve,
)
from sqlplus.execution.target import (
    OutputColumn,
    ResultColumn,
    TargetExecutionError,
    build_data_wrapper,
    describe_query,
    describe_query_async,
    open_data_cursor,
    open_data_cursor_async,
    target_transaction,
    target_transaction_async,
)
from sqlplus.secrets import Keyring
from sqlplus.targets import TargetPoolRegistry


def test_valid_reference_values_remain_accepted_at_exact_cell_cap() -> None:
    columns = (ResultColumn("text", "text", False),)
    values, cells = serialize_row(("éé",), columns, 4)
    assert values == ["éé"]
    assert cells == []


def test_utf8_cell_boundary_and_non_string_marker() -> None:
    columns = (
        ResultColumn("a", "text", False),
        ResultColumn("b", "bytea", False),
        ResultColumn("c", "integer[]", False),
    )
    values, cells = serialize_row(("é" * 9, "YWJjZGVmZ2g=", "[1,2,3,4,5]"), columns, 16)
    assert values == ["é…[truncated]", "YWJjZGVmZ2g=", [1, 2, 3, 4, 5]]
    assert cells == [0]
    assert len(values[0].encode()) == 16


@pytest.mark.parametrize(
    ("char", "cap"), [("A", 16), ("é", 16), ("中", 17), ("😀", 18)]
)
def test_utf8_cell_cap_preserves_whole_code_points(char: str, cap: int) -> None:
    value, cells = serialize_row(
        (char * 30,), (ResultColumn("value", "text", False),), cap
    )
    assert cells == [0]
    assert value[0].endswith("…[truncated]")
    assert len(value[0].encode("utf-8")) == cap


def test_array_normalization_rejects_nonfinite_and_keeps_decimal_and_bytea() -> None:
    columns = (
        ResultColumn("n", "numeric[]", False),
        ResultColumn("bytes", "bytea[]", False),
    )
    assert serialize_row(("[1.2500,2]", '["\\\\x000102"]'), columns, 64) == (
        [["1.2500", "2"], ["AAEC"]],
        [],
    )
    with pytest.raises(StreamError) as error:
        serialize_row(
            (' ["NaN"] ',), (ResultColumn("f", "double precision[]", False),), 64
        )
    assert error.value.error_class == "driver"


def test_wire_types_and_record_lf() -> None:
    columns = tuple(
        ResultColumn(str(index), pg_type, False)
        for index, pg_type in enumerate(
            (
                "date",
                "timestamp",
                "timestamptz",
                "numeric",
                "bigint",
                "boolean",
                "uuid",
                "jsonb",
                "integer[]",
            )
        )
    )
    values, cells = serialize_row(
        (
            date(2026, 9, 27),
            datetime(2026, 9, 27, 1, 2, 3, tzinfo=UTC).replace(tzinfo=None),
            datetime(2026, 9, 27, 1, 2, 3, tzinfo=UTC),
            Decimal("1.2300"),
            2**60,
            True,
            UUID("12345678-1234-5678-1234-567812345678"),
            '{"a":1}',
            "[1,null,2]",
        ),
        columns,
        65536,
    )
    record = encode_record({"type": "row", "values": values, "truncated_cells": cells})
    assert record.endswith(b"\n") and record.count(b"\n") == 1
    assert json.loads(record)["values"] == [
        "2026-09-27",
        "2026-09-27T01:02:03.000000",
        "2026-09-27T01:02:03.000000Z",
        "1.2300",
        str(2**60),
        True,
        "12345678-1234-5678-1234-567812345678",
        '{"a":1}',
        [1, None, 2],
    ]


def test_non_string_over_cap_uses_whole_marker_and_exact_boundary() -> None:
    columns = (
        ResultColumn("bytes", "bytea", False),
        ResultColumn("decimal", "numeric", False),
        ResultColumn("array", "integer[]", False),
    )
    values, cells = serialize_row(
        ("a" * 18, Decimal(123456789012345678), "[1,2,3,4,5,6,7,8,9]"), columns, 16
    )
    assert values == ["…[truncated]"] * 3
    assert cells == [0, 1, 2]
    assert serialize_row(("a" * 16,), columns[:1], 16) == (["a" * 16], [])
    assert serialize_row(
        (9223372036854775807,), (ResultColumn("big", "bigint", False),), 16
    ) == (["…[truncated]"], [0])


def test_exact_byte_reserve_first_row_error_and_positive_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    outcomes = []

    async def finish(connection, trace_id, outcome):
        outcomes.append(outcome)
        return trace_id, outcome.status, outcome.completeness

    monkeypatch.setattr(stream_module, "finish_run_async", finish)
    header = encode_record({"type": "header"})
    row = "x" * 50
    encoded_row = encode_record(
        {"type": "row", "index": 0, "values": [row], "links": [], "truncated_cells": []}
    )
    budget = resolve_budget("view")
    for _ in range(3):
        budget = replace(
            budget, byte_cap=len(header) + len(encoded_row) + trailer_reserve(budget)
        )

    class Cursor:
        def __init__(self, rows):
            self.rows = list(rows)

        async def fetchmany(self, size):
            result, self.rows = self.rows[:size], self.rows[size:]
            return result

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    async def collect(
        limit: int, rows: list[tuple[str]], run_budget=None
    ) -> list[dict]:
        now = datetime.now(UTC)
        run = RunRow(
            UUID("12345678-1234-5678-1234-567812345678"),
            "running",
            now,
            now + timedelta(seconds=20),
            "a" * 64,
        )
        current = monotonic()
        stream = RunStream(
            run=run,
            budget=replace(run_budget or budget, byte_cap=limit),
            assist_pool=Pool(),
            stack=AsyncExitStack(),
            cursor=Cursor(rows),
            columns=(ResultColumn("value", "text", False),),
            header=header,
            deadline=current + 5,
            started=current,
        )
        try:
            return [json.loads(record) async for record in stream]
        finally:
            await stream.aclose()

    exact = asyncio.run(collect(budget.byte_cap, [(row,)]))
    assert [record["type"] for record in exact] == ["header", "row", "trailer"]
    assert exact[-1]["completeness"] == "complete"
    assert exact[-1]["stats"]["byte_count"] == len(header) + len(encoded_row)
    assert outcomes[-1].status == "succeeded"

    exact_row_budget = replace(
        budget,
        row_cap=1,
        remaining_row_cap=1,
        result_cap=1,
        query_limit=2,
        page_size=1,
    )
    exact_row = asyncio.run(collect(budget.byte_cap, [(row,)], exact_row_budget))
    assert exact_row[-1]["completeness"] == "complete"

    page_budget = replace(
        budget,
        row_cap=2,
        remaining_row_cap=2,
        result_cap=1,
        query_limit=2,
        page_size=1,
    )
    page = asyncio.run(collect(budget.byte_cap, [(row,), (row,)], page_budget))
    assert page[-1]["completeness"] == "truncated"
    assert page[-1]["truncation_reasons"] == ["page_size"]

    no_progress = asyncio.run(collect(budget.byte_cap - 1, [(row,)]))
    assert [record["type"] for record in no_progress] == ["header", "trailer"]
    assert no_progress[-1]["error"]["error_class"] == "byte_cap"
    assert outcomes[-1].status == "failed"

    progress = asyncio.run(collect(budget.byte_cap, [(row,), (row,)]))
    assert [record["type"] for record in progress] == ["header", "row", "trailer"]
    assert progress[-1]["truncation_reasons"] == ["byte_cap"]
    assert outcomes[-1].status == "succeeded"


def test_lost_terminal_cas_uses_stored_error_and_assist_failure_is_eof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    budget = resolve_budget("view")
    now = datetime.now(UTC)
    run = RunRow(
        UUID("12345678-1234-5678-1234-567812345678"),
        "running",
        now,
        now + timedelta(seconds=20),
        "a" * 64,
    )

    class Cursor:
        async def fetchmany(self, size):
            return []

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    async def collect() -> list[dict]:
        current = monotonic()
        stream = RunStream(
            run=run,
            budget=budget,
            assist_pool=Pool(),
            stack=AsyncExitStack(),
            cursor=Cursor(),
            columns=(ResultColumn("value", "text", False),),
            header=encode_record({"type": "header"}),
            deadline=current + 5,
            started=current,
        )
        try:
            return [json.loads(record) async for record in stream]
        finally:
            await stream.aclose()

    async def lost(connection, trace_id, outcome):
        return None

    async def stored(connection, trace_id):
        return "cancelled", "cancelled"

    monkeypatch.setattr(stream_module, "finish_run_async", lost)
    monkeypatch.setattr(stream_module, "read_terminal_async", stored)
    records = asyncio.run(collect())
    assert [record["type"] for record in records] == ["header", "trailer"]
    assert records[-1]["error"]["error_class"] == "cancelled"

    async def assist_down(connection, trace_id, outcome):
        raise psycopg.OperationalError("raw assist text")

    monkeypatch.setattr(stream_module, "finish_run_async", assist_down)
    assert asyncio.run(collect()) == [{"type": "header"}]


@pytest.mark.parametrize(
    ("error_class", "status", "retryable", "message_key"),
    [
        ("invalid_parameter", 400, False, "run.invalid_parameter"),
        ("denied", 403, False, "run.denied"),
        ("sql_rejected", 422, False, "run.sql_rejected"),
        ("timeout", 504, True, "run.timeout"),
        ("byte_cap", 422, False, "run.byte_cap_too_small"),
        ("queue_timeout", 503, True, "run.queue_timeout"),
        ("schema_drift", 409, False, "run.schema_drift"),
        ("draft_conflict", 409, False, "run.draft_conflict"),
        ("connection", 503, True, "run.connection_unavailable"),
        ("driver", 502, False, "run.driver_error"),
        ("cancelled", 499, False, "run.cancelled"),
        ("deadline_reaper", 504, True, "run.deadline_reaper"),
    ],
)
def test_lost_cas_error_table_and_trailer_reserve(
    monkeypatch: pytest.MonkeyPatch,
    error_class: str,
    status: int,
    retryable: bool,
    message_key: str,
) -> None:
    import sqlplus.execution.stream as stream_module

    error = StreamError(error_class)
    assert (error.http_status, error.retryable, error.message_key) == (
        status,
        retryable,
        message_key,
    )
    budget = resolve_budget("view")
    now = datetime.now(UTC)
    run = RunRow(UUID(int=1), "running", now, now + timedelta(seconds=20), "a" * 64)

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    class Cursor:
        async def fetchmany(self, size):
            return []

    async def lost(*args):
        return None

    async def stored(*args):
        return "failed", error_class

    monkeypatch.setattr(stream_module, "finish_run_async", lost)
    monkeypatch.setattr(stream_module, "read_terminal_async", stored)

    async def collect():
        current = monotonic()
        stream = RunStream(
            run=run,
            budget=budget,
            assist_pool=Pool(),
            stack=AsyncExitStack(),
            cursor=Cursor(),
            columns=(),
            header=encode_record({"type": "header"}),
            deadline=current + 5,
            started=current,
        )
        async with stream:
            return [json.loads(record) async for record in stream]

    records = asyncio.run(collect())
    assert records[-1]["error"] == error.as_dict()
    assert len(encode_record(records[-1])) <= trailer_reserve(budget)


def test_unknown_stored_error_class_fails_closed() -> None:
    assert StreamError("unexpected").as_dict() == StreamError("driver").as_dict()


def test_early_aclose_keeps_sent_counts_and_stops_iteration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    outcomes = []
    closed = []

    async def finish(connection, trace_id, outcome):
        outcomes.append(outcome)
        return trace_id, outcome.status, outcome.completeness

    monkeypatch.setattr(stream_module, "finish_run_async", finish)

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    class Cursor:
        async def fetchmany(self, size):
            return [("one",), ("two",)]

    async def consume() -> None:
        now = datetime.now(UTC)
        current = monotonic()
        stack = AsyncExitStack()
        stack.push_async_callback(close_stack)
        stream = RunStream(
            run=RunRow(
                UUID("12345678-1234-5678-1234-567812345678"),
                "running",
                now,
                now + timedelta(seconds=20),
                "a" * 64,
            ),
            budget=resolve_budget("view"),
            assist_pool=Pool(),
            stack=stack,
            cursor=Cursor(),
            columns=(ResultColumn("value", "text", False),),
            header=encode_record({"type": "header"}),
            deadline=current + 5,
            started=current,
        )
        header = await anext(stream)
        row = await anext(stream)
        await stream.aclose()
        await stream.aclose()
        assert closed == [True]
        assert outcomes[0].status == "cancelled"
        assert outcomes[0].row_count == 1
        assert outcomes[0].byte_count == len(header) + len(row)
        with pytest.raises(StopAsyncIteration):
            await anext(stream)

    async def close_stack() -> None:
        closed.append(True)

    asyncio.run(consume())


@pytest.mark.parametrize(
    "stage",
    [
        "user",
        "fifo",
        "registry",
        "transaction",
        "descriptor",
        "rows",
        "between_rows",
        "between_rows_finally",
    ],
)
def test_raw_task_cancellation_releases_open_resources_without_terminal(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    import sqlplus.execution.stream as stream_module

    async def scenario() -> None:
        queue = AdmissionQueue()
        budget = resolve_budget(
            "view", connection_max_concurrency=1, max_concurrent_runs=1
        )
        now = datetime.now(UTC)
        run = RunRow(UUID(int=2), "running", now, now + timedelta(seconds=30), "a" * 64)
        reached = asyncio.Event()
        unblock = asyncio.Event()
        active_leases = 0
        in_transaction = False
        outcomes = []

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                nonlocal active_leases
                if stage == "registry":
                    reached.set()
                    await unblock.wait()
                active_leases += 1
                try:
                    yield object()
                finally:
                    active_leases -= 1

        class Pool:
            @asynccontextmanager
            async def connection(self):
                yield object()

        class Cursor:
            async def fetchmany(self, size):
                if stage == "rows":
                    reached.set()
                    await unblock.wait()
                return []

            async def close(self):
                pass

        @asynccontextmanager
        async def transaction(*args, **kwargs):
            nonlocal in_transaction
            in_transaction = True
            try:
                if stage == "transaction":
                    reached.set()
                    await unblock.wait()
                yield None
            finally:
                in_transaction = False

        async def descriptor(*args):
            if stage == "descriptor":
                reached.set()
                await unblock.wait()
            return object()

        async def no_op(*args):
            return None

        async def open_cursor(*args):
            return Cursor()

        async def finish(*args):
            outcomes.append(args[-1])

        monkeypatch.setattr(stream_module, "target_transaction_async", transaction)
        monkeypatch.setattr(stream_module, "describe_query_async", descriptor)
        monkeypatch.setattr(
            stream_module,
            "compare_schema_fingerprint",
            lambda *args: SimpleNamespace(matches=True),
        )
        monkeypatch.setattr(
            stream_module,
            "build_data_wrapper",
            lambda *args, **kwargs: SimpleNamespace(
                columns=(ResultColumn("value", "text", False),)
            ),
        )
        monkeypatch.setattr(stream_module, "lower_statement_timeout_async", no_op)
        monkeypatch.setattr(stream_module, "open_data_cursor_async", open_cursor)
        monkeypatch.setattr(stream_module, "finish_run_async", finish)

        registry = Registry()

        async def load_row():
            return None

        async def open_and_consume():
            stream = await open_run_stream(
                run=run,
                committed_monotonic=monotonic(),
                user_id=1,
                connection_id=7,
                registry=registry,
                load_row=load_row,
                admission=queue,
                assist_pool=Pool(),
                bind_sql="SELECT 1 AS value",
                bound_values={},
                expected_fingerprint="a" * 64,
                output_columns=(OutputColumn("value", True, "none"),),
                normalized_sort=(),
                budget=budget,
            )
            if stage == "between_rows_finally":
                try:
                    assert json.loads(await anext(stream))["type"] == "header"
                    reached.set()
                    await unblock.wait()
                finally:
                    await stream.aclose()
            else:
                async with stream:
                    if stage == "rows":
                        assert json.loads(await anext(stream))["type"] == "header"
                        await anext(stream)
                    if stage == "between_rows":
                        assert json.loads(await anext(stream))["type"] == "header"
                        reached.set()
                        await unblock.wait()

        @asynccontextmanager
        async def holder():
            if stage in {"user", "fifo"}:
                async with queue.lease(
                    registry,
                    1 if stage == "user" else 2,
                    7,
                    load_row,
                    budget,
                    deadline=monotonic() + 20,
                ):
                    yield
            else:
                yield

        async with holder():
            task = asyncio.create_task(open_and_consume())
            if stage in {"user", "fifo"}:
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert task in queue._waiters
            else:
                await asyncio.wait_for(reached.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert queue._users[1] == 0
        assert queue._connections[7] == 0
        assert active_leases == 0
        assert not in_transaction
        assert outcomes == []
        unblock.set()
        async with queue.lease(
            registry, 1, 7, load_row, budget, deadline=monotonic() + 5
        ):
            assert active_leases == 1

    asyncio.run(scenario())


def test_cancel_waiter_during_registry_acquisition_never_issues_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    async def scenario() -> None:
        queue = AdmissionQueue()
        budget = resolve_budget("view", max_concurrent_runs=1)
        now = datetime.now(UTC)
        run = RunRow(UUID(int=3), "running", now, now + timedelta(seconds=30), "a" * 64)
        acquiring = asyncio.Event()
        released = asyncio.Event()
        leases_issued = 0
        connection_returned = False
        outcomes = []

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                nonlocal connection_returned, leases_issued
                acquiring.set()
                try:
                    await released.wait()
                    leases_issued += 1
                    yield object()
                finally:
                    connection_returned = True
                    if leases_issued:
                        leases_issued -= 1

        class Pool:
            @asynccontextmanager
            async def connection(self):
                yield object()

        async def finish(connection, trace_id, outcome):
            outcomes.append(outcome)
            return trace_id, outcome.status, outcome.completeness

        async def load_row():
            return None

        monkeypatch.setattr(stream_module, "finish_run_async", finish)
        registry = Registry()
        task = asyncio.create_task(
            open_run_stream(
                run=run,
                committed_monotonic=monotonic(),
                user_id=1,
                connection_id=7,
                registry=registry,
                load_row=load_row,
                admission=queue,
                assist_pool=Pool(),
                bind_sql="SELECT 1",
                bound_values={},
                expected_fingerprint="a" * 64,
                output_columns=(),
                normalized_sort=(),
                budget=budget,
            )
        )
        await asyncio.wait_for(acquiring.wait(), 2)
        await queue.cancel_waiter(task)
        with pytest.raises(StreamError) as error:
            await asyncio.wait_for(task, 0.2)
        assert error.value.error_class == "cancelled"
        assert leases_issued == 0
        assert connection_returned
        assert queue._users[1] == 0
        assert queue._connections[7] == 0
        assert outcomes[0].status == "cancelled"
        released.set()
        async with queue.lease(
            registry, 1, 7, load_row, budget, deadline=monotonic() + 5
        ):
            assert leases_issued == 1
            await queue.cancel_waiter(asyncio.current_task())
            assert leases_issued == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("watcher_cancel", [False, True])
def test_real_registry_returns_getconn_before_issuance_on_cancel(
    monkeypatch: pytest.MonkeyPatch, watcher_cancel: bool
) -> None:
    require_postgres()
    keyring = Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)
    row = _row(keyring, _northwind_password(), row_id=781, max_concurrency=1)

    async def scenario() -> None:
        registry = TargetPoolRegistry(keyring)
        queue = AdmissionQueue()
        budget = resolve_budget("view", connection_max_concurrency=1)

        async def load_row():
            return row

        try:
            async with registry.lease(781, load_row, timeout_s=5):
                pass
            entry = registry._entries[781]
            pool = entry.pool
            getconn = pool.getconn
            putconn = pool.putconn
            returned = asyncio.Event()
            resume = asyncio.Event()
            counts = {"get": 0, "put": 0}

            async def counted_getconn(*args, **kwargs):
                connection = await getconn(*args, **kwargs)
                counts["get"] += 1
                returned.set()
                await resume.wait()
                return connection

            async def counted_putconn(connection):
                counts["put"] += 1
                await putconn(connection)

            monkeypatch.setattr(pool, "getconn", counted_getconn)
            monkeypatch.setattr(pool, "putconn", counted_putconn)

            async def acquire():
                async with queue.lease(
                    registry, 1, 781, load_row, budget, deadline=monotonic() + 5
                ):
                    pytest.fail("cancelled lease was issued")

            task = asyncio.create_task(acquire())
            await asyncio.wait_for(returned.wait(), 5)
            await registry._lock.acquire()
            resume.set()
            await asyncio.sleep(0)
            assert registry._lock.locked()
            if watcher_cancel:
                cancel = asyncio.create_task(queue.cancel_waiter(task))
                await asyncio.sleep(0)
                registry._lock.release()
                await cancel
                with pytest.raises(StreamError) as error:
                    await task
                assert error.value.error_class == "cancelled"
            else:
                task.cancel()
                registry._lock.release()
                with pytest.raises(asyncio.CancelledError):
                    await task
            async with queue.lease(
                registry, 1, 781, load_row, budget, deadline=monotonic() + 5
            ) as control:
                assert (
                    control.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
                )
            assert counts == {"get": 2, "put": 2}
            assert entry.leases == 0
            assert queue._users[1] == 0
            assert queue._connections[781] == 0
        finally:
            await registry.close()

    asyncio.run(
        scenario(),
        loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
    )


def test_repeated_cancellation_releases_admission_slots() -> None:
    async def scenario() -> None:
        queue = AdmissionQueue()
        budget = resolve_budget("view", connection_max_concurrency=1)
        entered = asyncio.Event()
        hold = asyncio.Event()

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                yield object()

        async def owner() -> None:
            async with queue.lease(
                Registry(), 1, 7, None, budget, deadline=monotonic() + 5
            ):
                entered.set()
                await hold.wait()

        async with anyio.create_task_group() as group:
            group.start_soon(owner)
            await entered.wait()
            await queue._condition.acquire()
            asyncio.get_running_loop().call_later(0.05, queue._condition.release)
            group.cancel_scope.cancel()
        async with asyncio.timeout(5):
            while queue._users[1] or queue._connections[7]:
                await asyncio.sleep(0.01)
        async with queue.lease(
            Registry(), 1, 7, None, budget, deadline=monotonic() + 5
        ):
            pass
        assert queue._users[1] == 0
        assert queue._connections[7] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("blocked_release", ["admission", "putconn", "registry_lock"])
def test_repeated_cancellation_closes_real_run_stream(
    monkeypatch: pytest.MonkeyPatch, blocked_release: str
) -> None:
    with throwaway_database(require_postgres()) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            budget = resolve_budget("view", connection_max_concurrency=1)
            run = create_run(
                assist,
                replace(
                    _run_create(user_id, connection_id, revision_id), budget=budget
                ),
            )
        keyring = Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)
        row = _row(keyring, _northwind_password(), row_id=connection_id)

        async def scenario() -> None:
            registry = TargetPoolRegistry(keyring)
            queue = AdmissionQueue()
            stack = AsyncExitStack()

            async def load_row():
                return row

            class Cursor:
                async def close(self):
                    pass

            class Pool:
                @asynccontextmanager
                async def connection(self):
                    pytest.fail("raw cancellation wrote a terminal row")
                    yield None

            try:
                connection = await stack.enter_async_context(
                    queue.lease(
                        registry,
                        user_id,
                        connection_id,
                        load_row,
                        budget,
                        deadline=monotonic() + 10,
                    )
                )
                backend_pid = connection.info.backend_pid
                await stack.enter_async_context(
                    target_transaction_async(connection, budget, run.trace_id)
                )
                cursor = Cursor()
                stack.push_async_callback(cursor.close)
                stream = RunStream(
                    run=run,
                    budget=budget,
                    assist_pool=Pool(),
                    stack=stack,
                    cursor=cursor,
                    target=connection,
                    columns=(),
                    header=encode_record({"type": "header"}),
                    deadline=monotonic() + 10,
                    started=monotonic(),
                )
                entry = registry._entries[connection_id]
                release_started = asyncio.Event()
                allow_release = asyncio.Event()
                if blocked_release == "putconn":
                    putconn = entry.pool.putconn

                    async def slow_putconn(conn):
                        release_started.set()
                        await allow_release.wait()
                        await putconn(conn)

                    monkeypatch.setattr(entry.pool, "putconn", slow_putconn)

                header_sent = asyncio.Event()

                async def consume():
                    async with stream:
                        async for record in stream:
                            assert record == stream.header
                            header_sent.set()
                            await anyio.sleep_forever()

                async with anyio.create_task_group() as group:
                    group.start_soon(consume)
                    await header_sent.wait()
                    if blocked_release == "admission":
                        await queue._condition.acquire()
                        asyncio.get_running_loop().call_later(
                            0.05, queue._condition.release
                        )
                    elif blocked_release == "registry_lock":
                        await registry._lock.acquire()
                        asyncio.get_running_loop().call_later(
                            0.05, registry._lock.release
                        )
                    else:
                        asyncio.get_running_loop().call_later(0.05, allow_release.set)
                    group.cancel_scope.cancel()
                async with asyncio.timeout(5):
                    while (
                        queue._users[user_id]
                        or queue._connections[connection_id]
                        or entry.leases
                    ):
                        await asyncio.sleep(0.01)
                if blocked_release == "putconn":
                    assert release_started.is_set()
                with psycopg.connect(require_postgres()) as admin:
                    assert admin.execute(
                        "SELECT state FROM pg_stat_activity WHERE pid = %s",
                        (backend_pid,),
                    ).fetchone() == ("idle",)
                async with queue.lease(
                    registry,
                    user_id,
                    connection_id,
                    load_row,
                    budget,
                    deadline=monotonic() + 5,
                ) as control:
                    assert (
                        control.info.transaction_status
                        == psycopg.pq.TransactionStatus.IDLE
                    )
            finally:
                await registry.close()

        asyncio.run(
            scenario(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
        with psycopg.connect(assist_url) as assist:
            assert assist.execute(
                "SELECT status FROM run WHERE trace_id = %s", (run.trace_id,)
            ).fetchone() == ("running",)


def test_repeated_cancellation_closes_real_named_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url = require_postgres()
    keyring = Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)
    target_row_password = _northwind_password()
    sql_text = "SELECT generate_series(1, 5000)::integer AS value"
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    target_dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
    with psycopg.connect(target_dsn, autocommit=True) as target:
        fingerprint = describe_query(target, sql_text, {}).fingerprint

    with throwaway_database(admin_url) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            budget = resolve_budget(
                "view", runtime={"page_size": 500}, connection_max_concurrency=1
            )
            run = create_run(
                assist,
                replace(
                    _run_create(user_id, connection_id, revision_id), budget=budget
                ),
            )
            started = monotonic()
        target_row = _row(
            keyring, target_row_password, row_id=connection_id, max_concurrency=1
        )

        async def scenario() -> int:
            registry = TargetPoolRegistry(keyring)
            admission = AdmissionQueue()

            async def load_row():
                return target_row

            class AssistPool:
                @asynccontextmanager
                async def connection(self):
                    async with await psycopg.AsyncConnection.connect(
                        assist_url
                    ) as connection:
                        yield connection

            lock_held = asyncio.Event()
            release_lock = asyncio.Event()

            async def hold_admission_lock() -> None:
                async with admission._condition:
                    lock_held.set()
                    await release_lock.wait()

            try:
                stream = await open_run_stream(
                    run=run,
                    committed_monotonic=started,
                    user_id=user_id,
                    connection_id=connection_id,
                    registry=registry,
                    load_row=load_row,
                    admission=admission,
                    assist_pool=AssistPool(),
                    bind_sql=sql_text,
                    bound_values={},
                    expected_fingerprint=fingerprint,
                    output_columns=(OutputColumn("value", True, "none"),),
                    normalized_sort=(),
                    budget=budget,
                )
                backend_pid = stream._target.info.backend_pid
                row_sent = asyncio.Event()
                sent_types = []

                async def consume() -> None:
                    async with stream:
                        async for record in stream:
                            sent_types.append(json.loads(record)["type"])
                            if sent_types[-1] == "row":
                                row_sent.set()
                                await anyio.sleep_forever()

                lock_holder = None
                try:
                    async with anyio.create_task_group() as group:
                        group.start_soon(consume)
                        await asyncio.wait_for(row_sent.wait(), 5)
                        lock_holder = asyncio.create_task(hold_admission_lock())
                        await asyncio.wait_for(lock_held.wait(), 5)
                        group.cancel_scope.cancel()
                finally:
                    release_lock.set()
                    if lock_holder is not None:
                        await lock_holder

                assert sent_types == ["header", "row"]
                entry = registry._entries[connection_id]
                async with asyncio.timeout(5):
                    while (
                        admission._users[user_id]
                        or admission._connections[connection_id]
                        or entry.leases
                        or entry.pool.get_stats()["pool_available"] != 1
                    ):
                        await asyncio.sleep(0.01)
                with psycopg.connect(admin_url) as admin:
                    assert admin.execute(
                        "SELECT state FROM pg_stat_activity WHERE pid = %s",
                        (backend_pid,),
                    ).fetchone() == ("idle",)
                async with registry.lease(connection_id, load_row, timeout_s=5) as conn:
                    assert conn.info.backend_pid == backend_pid
                    assert (
                        conn.info.transaction_status
                        == psycopg.pq.TransactionStatus.IDLE
                    )
                    assert not await (
                        await conn.execute(
                            "SELECT name FROM pg_cursors WHERE name LIKE 'sqlplus_%'"
                        )
                    ).fetchall()
                assert admission._users[user_id] == 0
                assert admission._connections[connection_id] == 0
                return backend_pid
            finally:
                await registry.close()

        backend_pid = asyncio.run(
            scenario(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
        with psycopg.connect(assist_url) as assist:
            assert assist.execute(
                "SELECT status FROM run WHERE trace_id = %s", (run.trace_id,)
            ).fetchone() == ("running",)
        assert backend_pid > 0


def test_repeated_cancellation_during_open_fifo_releases_slots() -> None:
    async def scenario() -> None:
        queue = AdmissionQueue()
        budget = resolve_budget(
            "view", max_concurrent_runs=2, connection_max_concurrency=1
        )
        now = datetime.now(UTC)
        run = RunRow(
            UUID(int=55), "running", now, now + timedelta(seconds=30), "a" * 64
        )
        holder_entered = asyncio.Event()
        leases = 0

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                nonlocal leases
                leases += 1
                yield object()

        class Pool:
            @asynccontextmanager
            async def connection(self):
                pytest.fail("raw cancellation wrote a terminal row")
                yield None

        async def holder():
            async with queue.lease(
                Registry(), 1, 7, None, budget, deadline=monotonic() + 10
            ):
                holder_entered.set()
                await anyio.sleep_forever()

        async def open_waiter():
            await open_run_stream(
                run=run,
                committed_monotonic=monotonic(),
                user_id=1,
                connection_id=7,
                registry=Registry(),
                load_row=None,
                admission=queue,
                assist_pool=Pool(),
                bind_sql="SELECT 1",
                bound_values={},
                expected_fingerprint="a" * 64,
                output_columns=(),
                normalized_sort=(),
                budget=budget,
            )

        async with anyio.create_task_group() as group:
            group.start_soon(holder)
            await holder_entered.wait()
            group.start_soon(open_waiter)
            async with asyncio.timeout(5):
                while len(queue._queues[7]) != 1:
                    await asyncio.sleep(0.01)
            await queue._condition.acquire()
            asyncio.get_running_loop().call_later(0.05, queue._condition.release)
            group.cancel_scope.cancel()
        async with asyncio.timeout(5):
            while queue._users[1] or queue._connections[7] or queue._queues[7]:
                await asyncio.sleep(0.01)
        assert leases == 1
        async with queue.lease(
            Registry(), 1, 7, None, budget, deadline=monotonic() + 5
        ):
            pass

    asyncio.run(scenario())


def test_async_with_break_closes_stream_and_records_sent_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    outcomes = []
    closed = []
    active_leases = []

    async def finish(connection, trace_id, outcome):
        outcomes.append(outcome)
        return trace_id, outcome.status, outcome.completeness

    monkeypatch.setattr(stream_module, "finish_run_async", finish)

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    class Cursor:
        async def fetchmany(self, size):
            return [("one",)]

    class Registry:
        @asynccontextmanager
        async def lease(self, connection_id, load_row, *, timeout_s):
            active_leases.append(connection_id)
            try:
                yield object()
            finally:
                active_leases.pop()

    async def scenario():
        now = datetime.now(UTC)
        current = monotonic()
        stack = AsyncExitStack()
        queue = AdmissionQueue()
        budget = resolve_budget(
            "view", connection_max_concurrency=1, max_concurrent_runs=1
        )

        async def load_row():
            return None

        await stack.enter_async_context(
            queue.lease(Registry(), 1, 7, load_row, budget, deadline=current + 5)
        )

        async def close():
            closed.append(True)

        stack.push_async_callback(close)
        stream = RunStream(
            run=RunRow(
                UUID(int=4), "running", now, now + timedelta(seconds=20), "a" * 64
            ),
            budget=budget,
            assist_pool=Pool(),
            stack=stack,
            cursor=Cursor(),
            columns=(ResultColumn("value", "text", False),),
            header=encode_record({"type": "header"}),
            deadline=current + 5,
            started=current,
        )
        async with stream:
            async for record in stream:
                assert json.loads(record)["type"] == "header"
                break
        assert closed == [True]
        assert outcomes[0].status == "cancelled"
        assert outcomes[0].row_count == 0
        assert outcomes[0].byte_count == len(stream.header)
        assert active_leases == []
        assert queue._users[1] == 0
        assert queue._connections[7] == 0

    asyncio.run(scenario())


def test_cleanup_failure_after_header_keeps_typed_error_trailer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    outcomes = []

    async def finish(connection, trace_id, outcome):
        outcomes.append(outcome)
        return trace_id, outcome.status, outcome.completeness

    async def bad_cleanup() -> None:
        raise psycopg.OperationalError("raw cleanup error")

    monkeypatch.setattr(stream_module, "finish_run_async", finish)

    class Pool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    class Cursor:
        async def fetchmany(self, size):
            raise psycopg.errors.QueryCanceled("raw timeout error")

    async def consume() -> list[dict]:
        now = datetime.now(UTC)
        current = monotonic()
        stack = AsyncExitStack()
        stack.push_async_callback(bad_cleanup)
        stream = RunStream(
            run=RunRow(
                UUID("12345678-1234-5678-1234-567812345678"),
                "running",
                now,
                now + timedelta(seconds=20),
                "a" * 64,
            ),
            budget=resolve_budget("view"),
            assist_pool=Pool(),
            stack=stack,
            cursor=Cursor(),
            columns=(ResultColumn("value", "text", False),),
            header=encode_record({"type": "header"}),
            deadline=current + 5,
            started=current,
        )
        return [json.loads(record) async for record in stream]

    records = asyncio.run(consume())
    assert [record["type"] for record in records] == ["header", "trailer"]
    assert records[-1]["error"]["error_class"] == "timeout"
    assert outcomes[0].error_class == "timeout"


def test_admission_fifo_timeout_and_release_without_lease() -> None:
    asyncio.run(_admission_fifo_timeout_and_release_without_lease())


async def _admission_fifo_timeout_and_release_without_lease() -> None:
    budget = resolve_budget("view", connection_max_concurrency=1, max_concurrent_runs=1)
    queue = AdmissionQueue()
    calls: list[int] = []

    class Registry:
        def lease(self, connection_id, load_row, *, timeout_s):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def lease():
                calls.append(connection_id)
                yield object()

            return lease()

    registry = Registry()

    async def load_row():
        return None

    async with queue.lease(
        registry, 1, 7, load_row, budget, deadline=asyncio.get_running_loop().time() + 5
    ):
        with pytest.raises(StreamError) as user_error:
            async with queue.lease(
                registry,
                1,
                7,
                load_row,
                replace(budget, queue_timeout_ms=20),
                deadline=asyncio.get_running_loop().time() + 5,
            ):
                pass
        assert user_error.value.error_class == "queue_timeout"
        with pytest.raises(StreamError) as error:
            async with queue.lease(
                registry,
                2,
                7,
                load_row,
                budget,
                deadline=asyncio.get_running_loop().time() + 0.02,
            ):
                pass
        assert error.value.error_class == "timeout"
        assert calls == [7]
    async with queue.lease(
        registry, 2, 7, load_row, budget, deadline=asyncio.get_running_loop().time() + 5
    ):
        assert calls == [7, 7]


def test_admission_connection_fifo_and_queue_timeout() -> None:
    asyncio.run(_admission_connection_fifo_and_queue_timeout())


async def _admission_connection_fifo_and_queue_timeout() -> None:
    budget = resolve_budget(
        "view",
        connection_max_concurrency=1,
        max_concurrent_runs=4,
        connection_budget={"queue_timeout_ms": 1000},
    )
    short_budget = replace(budget, queue_timeout_ms=20)
    queue = AdmissionQueue()
    leases: list[int] = []

    class Registry:
        @asynccontextmanager
        async def lease(self, connection_id, load_row, *, timeout_s):
            leases.append(connection_id)
            yield object()

    async def load_row():
        return None

    async def waiter(user_id: int) -> None:
        async with queue.lease(
            Registry(),
            user_id,
            11,
            load_row,
            budget,
            deadline=monotonic() + 5,
        ):
            leases.append(user_id)
            await asyncio.sleep(0.01)

    async with queue.lease(
        Registry(), 1, 11, load_row, budget, deadline=monotonic() + 5
    ):
        with pytest.raises(StreamError) as error:
            async with queue.lease(
                Registry(),
                4,
                11,
                load_row,
                short_budget,
                deadline=monotonic() + 5,
            ):
                pass
        assert error.value.error_class == "queue_timeout"
        first = asyncio.create_task(waiter(2))
        await asyncio.sleep(0)
        second = asyncio.create_task(waiter(3))
        await asyncio.sleep(0)
        assert leases == [11]
    await asyncio.gather(first, second)
    assert leases == [11, 11, 2, 11, 3]


def test_async_target_contract_on_northwind() -> None:
    require_postgres()
    asyncio.run(
        _async_target_contract_on_northwind(),
        loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
    )


def test_cancelled_open_rolls_back_real_target_and_keeps_run_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    with throwaway_database(require_postgres()) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            budget = resolve_budget("view")
            run = create_run(
                assist,
                replace(
                    _run_create(user_id, connection_id, revision_id), budget=budget
                ),
            )

        async def scenario() -> None:
            host = os.environ.get("SQLPLUS_PGHOST", "localhost")
            port = os.environ.get("SQLPLUS_PGPORT", "5432")
            dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
            reached = asyncio.Event()
            hold = asyncio.Event()
            queue = AdmissionQueue()
            returned = []

            class Registry:
                @asynccontextmanager
                async def lease(self, connection_id, load_row, *, timeout_s):
                    async with await psycopg.AsyncConnection.connect(
                        dsn, autocommit=True
                    ) as connection:
                        try:
                            yield connection
                        finally:
                            returned.append(connection.info.transaction_status)

            class Pool:
                @asynccontextmanager
                async def connection(self):
                    async with await psycopg.AsyncConnection.connect(
                        assist_url
                    ) as connection:
                        yield connection

            async def load_row():
                return None

            async def blocked_descriptor(*args):
                reached.set()
                await hold.wait()

            monkeypatch.setattr(
                stream_module, "describe_query_async", blocked_descriptor
            )
            registry = Registry()
            task = asyncio.create_task(
                open_run_stream(
                    run=run,
                    committed_monotonic=monotonic(),
                    user_id=user_id,
                    connection_id=connection_id,
                    registry=registry,
                    load_row=load_row,
                    admission=queue,
                    assist_pool=Pool(),
                    bind_sql="SELECT 1::integer AS value",
                    bound_values={},
                    expected_fingerprint="a" * 64,
                    output_columns=(OutputColumn("value", True, "none"),),
                    normalized_sort=(),
                    budget=budget,
                )
            )
            await asyncio.wait_for(reached.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert returned == [psycopg.pq.TransactionStatus.IDLE]
            assert queue._users[user_id] == 0
            assert queue._connections[connection_id] == 0
            async with (
                queue.lease(
                    registry,
                    user_id,
                    connection_id,
                    load_row,
                    budget,
                    deadline=monotonic() + 5,
                ) as control,
                target_transaction_async(control, budget, run.trace_id),
            ):
                assert await (await control.execute("SELECT 1")).fetchone() == (1,)

        asyncio.run(
            scenario(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
        with psycopg.connect(assist_url) as assist:
            assert assist.execute(
                "SELECT status FROM run WHERE trace_id = %s", (run.trace_id,)
            ).fetchone() == ("running",)


async def _async_target_contract_on_northwind() -> None:
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
    budget = resolve_budget("view")
    trace = UUID("12345678-1234-5678-1234-567812345678")
    async with await psycopg.AsyncConnection.connect(
        dsn, autocommit=True
    ) as connection:
        async with target_transaction_async(connection, budget, trace):
            settings = await (
                await connection.execute(
                    "SELECT current_setting('transaction_read_only'), current_setting('timezone'), "
                    "current_setting('statement_timeout')"
                )
            ).fetchone()
            assert settings == ("on", "UTC", "5s")
            descriptor = await describe_query_async(
                connection, "SELECT 1::integer AS value", {}
            )
            wrapper = build_data_wrapper(
                "SELECT 1::integer AS value",
                descriptor,
                (OutputColumn("value", True, "none"),),
                (),
                budget,
            )
            cursor = await open_data_cursor_async(connection, trace, wrapper)
            assert await cursor.fetchmany(2) == [(1,)]
            await cursor.close()
        assert connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert await (await connection.execute("SELECT 1")).fetchone() == (1,)
        async with target_transaction_async(connection, budget, trace):
            with pytest.raises(psycopg.Error) as caught:
                await connection.execute(
                    "CREATE TABLE public.s3b3_read_only_probe (id integer)"
                )
            assert caught.value.sqlstate == "25006"
        assert await (
            await connection.execute(
                "SELECT to_regclass('public.s3b3_read_only_probe')"
            )
        ).fetchone() == (None,)
        await connection.close()
        with pytest.raises(TargetExecutionError) as caught:
            async with target_transaction_async(connection, budget, trace):
                pass
        assert caught.value.error_class == "connection"
        with pytest.raises(TargetExecutionError) as caught:
            await describe_query_async(connection, "SELECT 1::integer AS value", {})
        assert caught.value.error_class == "connection"
        with pytest.raises(TargetExecutionError) as caught:
            await open_data_cursor_async(connection, trace, wrapper)
        assert caught.value.error_class == "connection"


def test_async_finish_run_cas_on_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    with throwaway_database(require_postgres()) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            run = create_run(
                assist,
                _run_create(user_id, connection_id, revision_id),
            )

        async def finish() -> None:
            async with await psycopg.AsyncConnection.connect(assist_url) as connection:
                outcome = TerminalOutcome("succeeded", "complete", None, 1, 100, 5)
                won = await finish_run_async(connection, run.trace_id, outcome)
                assert won == (run.trace_id, "succeeded", "complete")
                assert await finish_run_async(connection, run.trace_id, outcome) is None

        asyncio.run(
            finish(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
        with psycopg.connect(assist_url) as assist:
            assert assist.execute(
                "SELECT status, completeness, row_count, byte_count FROM run WHERE trace_id = %s",
                (run.trace_id,),
            ).fetchone() == ("succeeded", "complete", 1, 100)


def test_postgres_output_type_matrix() -> None:
    require_postgres()
    asyncio.run(
        _postgres_output_type_matrix(),
        loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
    )


async def _postgres_output_type_matrix() -> None:
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
    source = (
        "SELECT DATE '2026-09-27' AS d, "
        "TIMESTAMP '2026-09-27 01:02:03' AS ts, "
        "TIMESTAMPTZ '2026-09-27 01:02:03+00' AS tz, "
        "123.4500::numeric AS n, 9223372036854775807::bigint AS bi, "
        "'hello'::text AS txt, true AS flag, "
        "'12345678-1234-5678-1234-567812345678'::uuid AS u, "
        "decode('000102', 'hex')::bytea AS bytes, "
        "'{\"z\":1}'::json AS j, '{\"z\":1}'::jsonb AS jb, "
        "ARRAY[1,NULL,2]::integer[] AS ia, "
        "ARRAY['{\"x\":1}'::json] AS ja, "
        "ARRAY['{\"x\":1}'::jsonb] AS jba, "
        "ARRAY[TIMESTAMP '2026-09-27 01:02:03'] AS tsa, "
        "ARRAY[TIMESTAMPTZ '2026-09-27 01:02:03+00'] AS tza"
    )
    budget = resolve_budget("view")
    trace = UUID("12345678-1234-5678-1234-567812345678")
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as connection,
        target_transaction_async(connection, budget, trace),
    ):
        descriptor = await describe_query_async(connection, source, {})
        wrapper = build_data_wrapper(
            source,
            descriptor,
            tuple(
                OutputColumn(column.name, True, "none") for column in descriptor.columns
            ),
            (),
            budget,
        )
        cursor = await open_data_cursor_async(connection, trace, wrapper)
        row = (await cursor.fetchmany(1))[0]
        values, cells = serialize_row(row, wrapper.columns, budget.cell_cap)
        await cursor.close()
    assert cells == []
    assert values == [
        "2026-09-27",
        "2026-09-27T01:02:03.000000",
        "2026-09-27T01:02:03.000000Z",
        "123.4500",
        "9223372036854775807",
        "hello",
        True,
        "12345678-1234-5678-1234-567812345678",
        "AAEC",
        '{"z":1}',
        '{"z": 1}',
        [1, None, 2],
        ['{"x":1}'],
        ['{"x": 1}'],
        ["2026-09-27T01:02:03.000000"],
        ["2026-09-27T01:02:03.000000Z"],
    ]


def test_real_registry_stream_completes_and_returns_autocommit_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url = require_postgres()
    keyring = Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)
    target_password = _northwind_password()
    sql_text = "SELECT 1::integer AS value UNION ALL SELECT 2::integer AS value"
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    target_dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
    with psycopg.connect(target_dsn, autocommit=True) as target:
        fingerprint = describe_query(target, sql_text, {}).fingerprint

    with throwaway_database(admin_url) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            target_row = _row(keyring, target_password, row_id=connection_id)
            budget = resolve_budget("view")
            run = create_run(
                assist,
                replace(
                    _run_create(user_id, connection_id, revision_id), budget=budget
                ),
            )
            started = monotonic()

        async def scenario() -> list[dict[str, object]]:
            registry = TargetPoolRegistry(keyring)
            admission = AdmissionQueue()

            async def load_row():
                return target_row

            class AssistPool:
                @asynccontextmanager
                async def connection(self):
                    async with await psycopg.AsyncConnection.connect(
                        assist_url
                    ) as connection:
                        yield connection

            try:
                stream = await open_run_stream(
                    run=run,
                    committed_monotonic=started,
                    user_id=user_id,
                    connection_id=connection_id,
                    registry=registry,
                    load_row=load_row,
                    admission=admission,
                    assist_pool=AssistPool(),
                    bind_sql=sql_text,
                    bound_values={},
                    expected_fingerprint=fingerprint,
                    output_columns=(OutputColumn("value", True, "none"),),
                    normalized_sort=(),
                    budget=budget,
                )
                async with stream:
                    records = [json.loads(record) async for record in stream]
                entry = registry._entries[connection_id]
                assert entry.leases == 0
                assert entry.pool.get_stats()["pool_available"] == 1
                assert admission._users[user_id] == 0
                assert admission._connections[connection_id] == 0
                async with registry.lease(connection_id, load_row, timeout_s=5) as conn:
                    assert conn.autocommit
                    assert (
                        conn.info.transaction_status
                        == psycopg.pq.TransactionStatus.IDLE
                    )
                return records
            finally:
                await registry.close()

        records = asyncio.run(
            scenario(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
        assert [record["type"] for record in records] == [
            "header",
            "row",
            "row",
            "trailer",
        ]
        assert [record["values"] for record in records[1:-1]] == [[1], [2]]
        assert records[-1]["completeness"] == "complete"
        with psycopg.connect(assist_url) as assist:
            assert assist.execute(
                "SELECT status, completeness, row_count FROM run WHERE trace_id = %s",
                (run.trace_id,),
            ).fetchone() == ("succeeded", "complete", 2)


def test_ux5_500_rows_terminal_visible_after_trailer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    serializations = 0
    fetch_sizes: list[int] = []
    original_serialize = stream_module.serialize_row
    original_open_cursor = stream_module.open_data_cursor_async

    def count_serialization(*args):
        nonlocal serializations
        serializations += 1
        return original_serialize(*args)

    async def tracked_cursor(*args):
        cursor = await original_open_cursor(*args)

        class TrackedCursor:
            async def fetchmany(self, size):
                fetch_sizes.append(size)
                return await cursor.fetchmany(size)

            async def close(self):
                await cursor.close()

        return TrackedCursor()

    monkeypatch.setattr(stream_module, "serialize_row", count_serialization)
    monkeypatch.setattr(stream_module, "open_data_cursor_async", tracked_cursor)
    with throwaway_database(require_postgres()) as assist_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", assist_url)
        upgrade_head()
        with psycopg.connect(assist_url) as assist:
            user_id, connection_id, revision_id, _ = _seed_run_fk_rows(assist)
            budget = resolve_budget("view", runtime={"page_size": 500})
            request = _run_create(user_id, connection_id, revision_id)
            from dataclasses import replace

            run = create_run(assist, replace(request, budget=budget))
            started = monotonic()
            host = os.environ.get("SQLPLUS_PGHOST", "localhost")
            port = os.environ.get("SQLPLUS_PGPORT", "5432")
            target_dsn = (
                f"host={host} port={port} dbname=northwind_100k user=northwind_ro"
            )
            sql_text = "SELECT order_id::integer AS value FROM order_details"
            with psycopg.connect(target_dsn, autocommit=True) as target:
                fingerprint = describe_query(target, sql_text, {}).fingerprint

            class Registry:
                @asynccontextmanager
                async def lease(self, connection_id, load_row, *, timeout_s):
                    async with await psycopg.AsyncConnection.connect(
                        target_dsn, autocommit=True
                    ) as connection:
                        yield connection

            class Pool:
                @asynccontextmanager
                async def connection(self):
                    async with await psycopg.AsyncConnection.connect(
                        assist_url
                    ) as connection:
                        yield connection

            async def load_row():
                return None

            async def consume():
                stream = await open_run_stream(
                    run=run,
                    committed_monotonic=started,
                    user_id=user_id,
                    connection_id=connection_id,
                    registry=Registry(),
                    load_row=load_row,
                    admission=AdmissionQueue(),
                    assist_pool=Pool(),
                    bind_sql=sql_text,
                    bound_values={},
                    expected_fingerprint=fingerprint,
                    output_columns=(OutputColumn("value", True, "none"),),
                    normalized_sort=(),
                    budget=budget,
                )
                try:
                    records = [json.loads(record) async for record in stream]
                finally:
                    await stream.aclose()
                return records

            records = asyncio.run(
                consume(),
                loop_factory=lambda: asyncio.SelectorEventLoop(
                    selectors.SelectSelector()
                ),
            )
            assert records[0]["type"] == "header"
            assert len(records) == 502
            assert all(record["type"] == "row" for record in records[1:-1])
            assert records[-1]["completeness"] == "truncated"
            assert records[-1]["truncation_reasons"] == ["row_cap"]
            assert records[-1]["stats"]["row_count"] == 500
            assert serializations == 500
            assert fetch_sizes == [500, 1]
            assert assist.execute(
                "SELECT status, completeness, row_count FROM run WHERE trace_id = %s",
                (run.trace_id,),
            ).fetchone() == ("succeeded", "truncated", 500)


def test_m_mem_view_server_bound_and_rss() -> None:
    require_postgres()
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    dsn = f"host={host} port={port} dbname=northwind user=northwind_ro"
    process = psutil.Process(os.getpid())
    baseline_samples = []
    for index in range(5):
        baseline_samples.append(process.memory_info().rss)
        if index < 4:
            time.sleep(1)
    baseline = statistics.median(baseline_samples)
    samples = [process.memory_info().rss]
    done = threading.Event()

    def sample() -> None:
        while not done.wait(0.5):
            samples.append(process.memory_info().rss)

    thread = threading.Thread(target=sample)
    thread.start()
    try:
        with psycopg.connect(dsn, autocommit=True) as target:
            budget = resolve_budget("view")
            source = "SELECT repeat('x', 50000000)::text AS value"
            descriptor = describe_query(target, source, {})
            wrapper = build_data_wrapper(
                source, descriptor, (OutputColumn("value", True, "none"),), (), budget
            )
            trace = UUID("12345678-1234-5678-1234-567812345678")
            with target_transaction(target, budget, trace):
                cursor = open_data_cursor(target, trace, wrapper)
                row = cursor.fetchmany(1)[0]
                assert len(row[0]) <= budget.cell_cap + 1
                values, cells = serialize_row(row, wrapper.columns, budget.cell_cap)
                assert cells == [0]
                assert len(values[0].encode()) == budget.cell_cap
                assert values[0].endswith("…[truncated]")
                cursor.close()
    finally:
        done.set()
        thread.join()
        for _ in range(3):
            samples.append(process.memory_info().rss)
            time.sleep(0.5)
    assert max(samples) <= baseline + 150 * 1024 * 1024

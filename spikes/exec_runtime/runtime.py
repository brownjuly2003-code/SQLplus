from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import selectors
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import uvicorn
from psycopg import pq
from psycopg.conninfo import make_conninfo
from psycopg.errors import QueryCanceled
from psycopg_pool import AsyncConnectionPool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

BATCH_SIZE = 500
DIRECT_SLEEP_SQL = "/* sqlplus_s1b3_sleep */ SELECT pg_sleep(30)"
HEAVY_SQL = """/* sqlplus_s1b3_heavy */
SELECT count(*)
FROM order_details AS left_rows
CROSS JOIN order_details AS right_rows
"""
STREAM_SQL = """/* sqlplus_s1b3_stream */
SELECT item, pg_sleep(0.1)
FROM generate_series(1, 1_000) AS item
"""


def run_async(awaitable: Awaitable[Any]) -> Any:
    if os.name == "nt":
        return asyncio.run(
            awaitable,
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    return asyncio.run(awaitable)


def _target_port() -> int:
    return int(os.environ.get("SQLPLUS_PGPORT", "5432"))


def _target_conninfo(application_name: str) -> str:
    return make_conninfo(
        host="localhost",
        port=_target_port(),
        dbname="northwind_1m",
        user="northwind_ro",
        application_name=application_name,
    )


def _observer_conninfo() -> str:
    return make_conninfo(
        host="localhost",
        port=_target_port(),
        dbname="northwind_1m",
        user="postgres",
        application_name="sqlplus_s1b3_observer",
    )


def _new_pool(application_name: str, max_size: int = 1) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        _target_conninfo(application_name),
        min_size=0,
        max_size=max_size,
        open=False,
        kwargs={"autocommit": True},
        timeout=5.0,
        max_idle=60.0,
        name=application_name,
    )


async def _open_pool(pool: AsyncConnectionPool) -> None:
    await pool.open()
    await pool.wait(timeout=5.0)


def _checked_milliseconds(value: int) -> int:
    milliseconds = int(value)
    if milliseconds <= 0 or milliseconds > 120_000:
        raise ValueError("timeout must be between 1 and 120000 milliseconds")
    return milliseconds


async def _begin_read_only(
    connection: psycopg.AsyncConnection,
    *,
    statement_timeout_ms: int = 5_000,
    lock_timeout_ms: int = 1_000,
    idle_timeout_ms: int = 5_000,
) -> None:
    statement_timeout_ms = _checked_milliseconds(statement_timeout_ms)
    lock_timeout_ms = _checked_milliseconds(lock_timeout_ms)
    idle_timeout_ms = _checked_milliseconds(idle_timeout_ms)
    await connection.execute("BEGIN READ ONLY")
    await connection.execute(
        f"SET LOCAL statement_timeout = '{statement_timeout_ms}ms'"
    )
    await connection.execute(f"SET LOCAL lock_timeout = '{lock_timeout_ms}ms'")
    await connection.execute(
        f"SET LOCAL idle_in_transaction_session_timeout = '{idle_timeout_ms}ms'"
    )
    await connection.execute("SET LOCAL timezone = 'UTC'")


async def _rollback(connection: psycopg.AsyncConnection) -> None:
    if connection.info.transaction_status != pq.TransactionStatus.IDLE:
        await connection.rollback()


def _setting_milliseconds(value: str) -> int:
    units = (("ms", 1.0), ("min", 60_000.0), ("s", 1_000.0))
    for suffix, multiplier in units:
        if value.endswith(suffix):
            return round(float(value[: -len(suffix)]) * multiplier)
    return round(float(value))


async def _observer() -> psycopg.AsyncConnection:
    return await psycopg.AsyncConnection.connect(_observer_conninfo(), autocommit=True)


async def _backend_snapshot(
    observer: psycopg.AsyncConnection, backend_pid: int
) -> dict[str, Any] | None:
    cursor = await observer.execute(
        """
        SELECT state, xact_start IS NOT NULL, query
        FROM pg_stat_activity
        WHERE pid = %s
        """,
        (backend_pid,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    return {"state": row[0], "transaction_open": row[1], "query": row[2]}


def _is_active(snapshot: dict[str, Any] | None, marker: str) -> bool:
    return bool(
        snapshot
        and snapshot["state"] in {"active", "fastpath function call"}
        and marker in snapshot["query"]
        and snapshot["transaction_open"]
    )


def _is_transaction_closed(snapshot: dict[str, Any] | None) -> bool:
    return bool(
        snapshot is None
        or (
            snapshot["state"] not in {"active", "fastpath function call"}
            and not str(snapshot["state"]).startswith("idle in transaction")
            and not snapshot["transaction_open"]
        )
    )


async def _wait_for_backend(
    observer: psycopg.AsyncConnection,
    backend_pid: int,
    predicate: Callable[[dict[str, Any] | None], bool],
    *,
    timeout: float,
) -> dict[str, Any] | None:
    deadline = time.perf_counter() + timeout
    last_snapshot: dict[str, Any] | None = None
    while time.perf_counter() < deadline:
        last_snapshot = await _backend_snapshot(observer, backend_pid)
        if predicate(last_snapshot):
            return last_snapshot
        await asyncio.sleep(0.005)
    raise AssertionError(
        f"backend {backend_pid} did not reach expected state: {last_snapshot}"
    )


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def _timing_summary(values: list[float]) -> dict[str, float | int]:
    return {
        "samples": len(values),
        "p50_ms": round(statistics.median(values), 4),
        "p95_ms": round(_percentile(values, 0.95), 4),
        "max_ms": round(max(values), 4),
    }


async def probe_transaction_contract() -> dict[str, Any]:
    pool = _new_pool(f"sqlplus_s1b3_transaction_{uuid.uuid4().hex[:8]}")
    await _open_pool(pool)
    try:
        async with pool.connection() as connection:
            await _begin_read_only(connection)
            settings_cursor = await connection.execute(
                """
                SELECT current_setting('transaction_read_only'),
                       current_setting('statement_timeout'),
                       current_setting('lock_timeout'),
                       current_setting('idle_in_transaction_session_timeout'),
                       current_setting('timezone')
                """
            )
            settings = await settings_cursor.fetchone()
            assert settings is not None
            cursor_name = f"sqlplus_s1b3_{uuid.uuid4().hex}"
            async with connection.cursor(name=cursor_name) as cursor:
                await cursor.execute(
                    """
                    SELECT order_id, product_id
                    FROM order_details
                    ORDER BY order_id, product_id
                    LIMIT 750
                    """
                )
                first_batch = await cursor.fetchmany(BATCH_SIZE)
                second_batch = await cursor.fetchmany(BATCH_SIZE)
                exhausted = await cursor.fetchmany(BATCH_SIZE)
                cursor_named = cursor.name == cursor_name
            await _rollback(connection)
        assert not exhausted
        return {
            "transaction_read_only": settings[0],
            "statement_timeout_ms": _setting_milliseconds(settings[1]),
            "lock_timeout_ms": _setting_milliseconds(settings[2]),
            "idle_timeout_ms": _setting_milliseconds(settings[3]),
            "timezone": settings[4],
            "cursor_named": cursor_named,
            "batch_size": BATCH_SIZE,
            "batch_lengths": [len(first_batch), len(second_batch)],
        }
    finally:
        await pool.close()


async def probe_error_states() -> dict[str, str]:
    pool = _new_pool(f"sqlplus_s1b3_errors_{uuid.uuid4().hex[:8]}")
    await _open_pool(pool)
    try:
        async with pool.connection() as connection:
            await _begin_read_only(connection, statement_timeout_ms=100)
            try:
                await connection.execute("SELECT pg_sleep(1)")
            except QueryCanceled as error:
                timeout_sqlstate = error.sqlstate
            else:
                raise AssertionError("statement_timeout did not cancel pg_sleep")
            finally:
                await _rollback(connection)

        async with pool.connection() as connection:
            await _begin_read_only(connection)
            try:
                await connection.execute(
                    "CREATE TABLE public.sqlplus_s1b3_forbidden(id integer)"
                )
            except psycopg.Error as error:
                write_sqlstate = error.sqlstate
            else:
                raise AssertionError("CREATE TABLE unexpectedly succeeded in READ ONLY")
            finally:
                await _rollback(connection)

        return {
            "timeout_error_class": (
                "timeout" if timeout_sqlstate == "57014" else "unexpected"
            ),
            "timeout_sqlstate": str(timeout_sqlstate),
            "write_sqlstate": str(write_sqlstate),
        }
    finally:
        await pool.close()


async def _direct_cancel_sample(
    pool: AsyncConnectionPool,
    observer: psycopg.AsyncConnection,
    *,
    sql: str,
    marker: str,
) -> dict[str, Any]:
    async with pool.connection() as connection:
        await _begin_read_only(
            connection,
            statement_timeout_ms=60_000,
            lock_timeout_ms=5_000,
            idle_timeout_ms=60_000,
        )
        pid_cursor = await connection.execute("SELECT pg_backend_pid()")
        backend_pid = (await pid_cursor.fetchone())[0]
        cancel_requested = asyncio.Event()
        cancel_started = 0.0

        async def cancel_from_another_task() -> None:
            nonlocal cancel_started
            await cancel_requested.wait()
            cancel_started = time.perf_counter()
            await connection.cancel_safe(timeout=5.0)

        cancel_task = asyncio.create_task(cancel_from_another_task())
        query_task = asyncio.create_task(connection.execute(sql))
        try:
            await _wait_for_backend(
                observer,
                backend_pid,
                lambda snapshot: _is_active(snapshot, marker),
                timeout=3.0,
            )
            cancel_requested.set()
            try:
                await query_task
            except QueryCanceled as error:
                sqlstate = error.sqlstate
            else:
                raise AssertionError(f"{marker} completed before cancellation")
            await cancel_task
            elapsed_ms = (time.perf_counter() - cancel_started) * 1_000
        finally:
            if not query_task.done():
                query_task.cancel()
            if not cancel_task.done():
                cancel_task.cancel()
            await asyncio.gather(query_task, cancel_task, return_exceptions=True)
            await _rollback(connection)

        clean_snapshot = await _wait_for_backend(
            observer,
            backend_pid,
            _is_transaction_closed,
            timeout=2.0,
        )
        return {
            "elapsed_ms": elapsed_ms,
            "sqlstate": sqlstate,
            "active_before_cancel": True,
            "transaction_closed": _is_transaction_closed(clean_snapshot),
        }


async def measure_direct_cancellation(
    *, warmups: int, repetitions: int
) -> dict[str, Any]:
    application_name = f"sqlplus_s1b3_direct_{uuid.uuid4().hex[:8]}"
    pool = _new_pool(application_name)
    observer = await _observer()
    await _open_pool(pool)
    workloads = {
        "pg_sleep": (DIRECT_SLEEP_SQL, "sqlplus_s1b3_sleep"),
        "heavy_northwind": (HEAVY_SQL, "sqlplus_s1b3_heavy"),
    }
    result: dict[str, Any] = {"warmups": warmups, "repetitions": repetitions}
    try:
        for workload, (sql, marker) in workloads.items():
            for _ in range(warmups):
                await _direct_cancel_sample(pool, observer, sql=sql, marker=marker)
            samples = [
                await _direct_cancel_sample(pool, observer, sql=sql, marker=marker)
                for _ in range(repetitions)
            ]
            timings = [sample["elapsed_ms"] for sample in samples]
            result[workload] = {
                **_timing_summary(timings),
                "all_active_before_cancel": all(
                    sample["active_before_cancel"] for sample in samples
                ),
                "all_sqlstate_57014": all(
                    sample["sqlstate"] == "57014" for sample in samples
                ),
                "all_transactions_closed": all(
                    sample["transaction_closed"] for sample in samples
                ),
            }
        return result
    finally:
        await pool.close()
        await observer.close()


async def _connection_count(
    observer: psycopg.AsyncConnection, application_name: str
) -> int:
    cursor = await observer.execute(
        """
        SELECT count(*)
        FROM pg_stat_activity
        WHERE datname = 'northwind_1m' AND application_name = %s
        """,
        (application_name,),
    )
    return (await cursor.fetchone())[0]


async def probe_pool_cleanup(*, repetitions: int) -> dict[str, Any]:
    application_name = f"sqlplus_s1b3_pool_{uuid.uuid4().hex[:8]}"
    pool_max_size = 1
    pool = _new_pool(application_name, max_size=pool_max_size)
    observer = await _observer()
    await _open_pool(pool)
    all_idle_before_reuse = True
    control_queries = 0
    cancelled = 0
    timed_out = 0
    max_connections = 0
    try:
        for index in range(repetitions):
            async with pool.connection() as connection:
                if index % 2 == 0:
                    await _begin_read_only(
                        connection,
                        statement_timeout_ms=60_000,
                        idle_timeout_ms=60_000,
                    )
                    query_task = asyncio.create_task(
                        connection.execute(DIRECT_SLEEP_SQL)
                    )

                    async def cancel_soon() -> None:
                        await asyncio.sleep(0.01)
                        await connection.cancel_safe(timeout=5.0)

                    cancel_task = asyncio.create_task(cancel_soon())
                    try:
                        await query_task
                    except QueryCanceled as error:
                        assert error.sqlstate == "57014"
                        cancelled += 1
                    else:
                        raise AssertionError("pool cancellation probe completed")
                    await cancel_task
                else:
                    await _begin_read_only(connection, statement_timeout_ms=100)
                    try:
                        await connection.execute("SELECT pg_sleep(1)")
                    except QueryCanceled as error:
                        assert error.sqlstate == "57014"
                        timed_out += 1
                    else:
                        raise AssertionError("pool timeout probe completed")
                await _rollback(connection)

            async with pool.connection() as connection:
                all_idle_before_reuse = all_idle_before_reuse and (
                    connection.info.transaction_status == pq.TransactionStatus.IDLE
                )
                cursor = await connection.execute("SELECT 1")
                assert (await cursor.fetchone())[0] == 1
                assert connection.info.transaction_status == pq.TransactionStatus.IDLE
                control_queries += 1
            max_connections = max(
                max_connections,
                await _connection_count(observer, application_name),
            )

        stats = pool.get_stats()
        pool_available = stats.get("pool_available", -1)
    finally:
        await pool.close()

    deadline = time.perf_counter() + 2.0
    connections_after_close = await _connection_count(observer, application_name)
    while connections_after_close and time.perf_counter() < deadline:
        await asyncio.sleep(0.01)
        connections_after_close = await _connection_count(observer, application_name)
    await observer.close()
    return {
        "repetitions": repetitions,
        "cancelled": cancelled,
        "timed_out": timed_out,
        "control_queries": control_queries,
        "all_idle_before_reuse": all_idle_before_reuse,
        "pool_max_size": pool_max_size,
        "max_connections": max_connections,
        "pool_available_at_end": pool_available,
        "connections_after_close": connections_after_close,
    }


@dataclass
class RunRecord:
    token: str
    status: str = "running"
    cause: str | None = None
    backend_pid: int | None = None
    connection: psycopg.AsyncConnection | None = None
    fetch_started: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def request_cancel(self, cause: str) -> None:
        async with self.cancel_lock:
            if self.cause is None:
                self.cause = cause
            connection = self.connection
        if connection is not None and not self.done.is_set():
            await connection.cancel_safe(timeout=5.0)


class RuntimeController:
    def __init__(self, application_name: str) -> None:
        self.application_name = application_name
        self.pool = _new_pool(application_name)
        self.records: dict[str, RunRecord] = {}
        self.draining = False

    async def open(self) -> None:
        await _open_pool(self.pool)

    async def close(self) -> None:
        await self.cancel_active("shutdown")
        if self.records:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(
                        *(record.done.wait() for record in self.records.values())
                    ),
                    timeout=5.0,
                )
        await self.pool.close()

    def create_record(self, token: str) -> RunRecord:
        record = RunRecord(token=token)
        self.records[token] = record
        return record

    def begin_drain(self) -> None:
        self.draining = True

    async def cancel_active(self, cause: str) -> None:
        active = [
            record
            for record in self.records.values()
            if record.status == "running" and not record.done.is_set()
        ]
        await asyncio.gather(
            *(record.request_cancel(cause) for record in active),
            return_exceptions=False,
        )

    async def wait_for_active_runs(self, timeout: float = 5.0) -> None:
        active = [
            record.done.wait()
            for record in self.records.values()
            if record.status == "running"
        ]
        if active:
            await asyncio.wait_for(asyncio.gather(*active), timeout=timeout)

    async def control_query(self) -> bool:
        async with self.pool.connection(timeout=5.0) as connection:
            if connection.info.transaction_status != pq.TransactionStatus.IDLE:
                return False
            cursor = await connection.execute("SELECT 1")
            value = (await cursor.fetchone())[0]
            return bool(
                value == 1
                and connection.info.transaction_status == pq.TransactionStatus.IDLE
            )


class RuntimeStream:
    def __init__(self, controller: RuntimeController, record: RunRecord) -> None:
        self.controller = controller
        self.record = record

    async def _watch_disconnect(self, receive: Receive) -> None:
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                await self.record.request_cancel("disconnect")
                return

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        watcher: asyncio.Task[None] | None = None
        response_started = False
        try:
            async with self.controller.pool.connection(timeout=5.0) as connection:
                self.record.connection = connection
                await _begin_read_only(
                    connection,
                    statement_timeout_ms=60_000,
                    idle_timeout_ms=60_000,
                )
                pid_cursor = await connection.execute("SELECT pg_backend_pid()")
                self.record.backend_pid = (await pid_cursor.fetchone())[0]
                cursor = connection.cursor(name=f"sqlplus_stream_{self.record.token}")
                await cursor.execute(STREAM_SQL)
                watcher = asyncio.create_task(self._watch_disconnect(receive))
                await send(
                    {
                        "type": "http.response.start",
                        "status": 200,
                        "headers": [
                            (
                                b"content-type",
                                b"application/x-ndjson; charset=utf-8",
                            )
                        ],
                    }
                )
                header = {
                    "type": "header",
                    "trace_id": self.record.token,
                    "columns": [{"name": "item", "pg_type": "integer"}],
                    "page": {"offset": 0, "size": BATCH_SIZE},
                }
                await send(
                    {
                        "type": "http.response.body",
                        "body": (json.dumps(header) + "\n").encode(),
                        "more_body": True,
                    }
                )
                response_started = True
                self.record.fetch_started.set()
                try:
                    rows = await cursor.fetchmany(BATCH_SIZE)
                    for index, row in enumerate(rows):
                        line = {
                            "type": "row",
                            "index": index,
                            "values": [row[0]],
                            "links": [],
                            "truncated_cells": [],
                        }
                        await send(
                            {
                                "type": "http.response.body",
                                "body": (json.dumps(line) + "\n").encode(),
                                "more_body": True,
                            }
                        )
                    self.record.status = "succeeded"
                except QueryCanceled:
                    self.record.status = "cancelled" if self.record.cause else "failed"
                finally:
                    with contextlib.suppress(psycopg.Error):
                        await cursor.close()
                    await _rollback(connection)
                    self.record.connection = None

                if response_started:
                    trailer = {
                        "type": "trailer",
                        "completeness": None,
                        "error": (
                            {"error_class": "cancelled"}
                            if self.record.status == "cancelled"
                            else None
                        ),
                    }
                    with contextlib.suppress(Exception):
                        await send(
                            {
                                "type": "http.response.body",
                                "body": (json.dumps(trailer) + "\n").encode(),
                                "more_body": False,
                            }
                        )
        except Exception:
            self.record.status = "failed"
            raise
        finally:
            if watcher is not None and not watcher.done():
                watcher.cancel()
            if watcher is not None:
                await asyncio.gather(watcher, return_exceptions=True)
            if self.record.status == "running":
                self.record.status = "cancelled" if self.record.cause else "failed"
            self.record.connection = None
            self.record.done.set()


def create_app(controller: RuntimeController) -> Starlette:
    @asynccontextmanager
    async def lifespan(app: Starlette):
        await controller.open()
        yield
        await controller.close()

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"ready": True})

    async def stream(request: Request) -> JSONResponse | RuntimeStream:
        if controller.draining:
            return JSONResponse({"error": "draining"}, status_code=503)
        token = request.query_params.get("token") or uuid.uuid4().hex
        return RuntimeStream(controller, controller.create_record(token))

    async def status(request: Request) -> JSONResponse:
        token = request.path_params["token"]
        record = controller.records.get(token)
        if record is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return JSONResponse(
            {
                "token": token,
                "status": record.status,
                "cause": record.cause,
                "backend_pid": record.backend_pid,
                "fetch_started": record.fetch_started.is_set(),
            }
        )

    return Starlette(
        routes=[
            Route("/health", health),
            Route("/stream", stream),
            Route("/status/{token}", status),
        ],
        lifespan=lifespan,
    )


def _reserve_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _async_http_request(
    port: int, path: str
) -> tuple[int, bytes, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    data = bytearray()
    while b"\r\n\r\n" not in data:
        block = await asyncio.wait_for(reader.read(4_096), timeout=3.0)
        if not block:
            break
        data.extend(block)
    first_line = bytes(data).split(b"\r\n", 1)[0]
    status = int(first_line.split()[1])
    return status, bytes(data), writer


async def _wait_uvicorn_started(server: uvicorn.Server) -> None:
    deadline = time.perf_counter() + 5.0
    while not server.started and time.perf_counter() < deadline:
        await asyncio.sleep(0.01)
    if not server.started:
        raise AssertionError("uvicorn did not start within 5 seconds")


async def _socket_sample(
    controller: RuntimeController,
    observer: psycopg.AsyncConnection,
    port: int,
) -> dict[str, Any]:
    token = uuid.uuid4().hex
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        (
            f"GET /stream?token={token} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Connection: keep-alive\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    response = bytearray()
    while b'"type": "header"' not in response:
        block = await asyncio.wait_for(reader.read(4_096), timeout=5.0)
        if not block:
            raise AssertionError("stream ended before the NDJSON header")
        response.extend(block)

    record = controller.records[token]
    await asyncio.wait_for(record.fetch_started.wait(), timeout=2.0)
    assert record.backend_pid is not None
    await _wait_for_backend(
        observer,
        record.backend_pid,
        lambda snapshot: _is_active(snapshot, f"sqlplus_stream_{token}"),
        timeout=3.0,
    )
    disconnected_at = time.perf_counter()
    writer.transport.abort()
    await asyncio.wait_for(record.done.wait(), timeout=5.0)
    control_query_succeeded = await controller.control_query()
    clean_snapshot = await _wait_for_backend(
        observer,
        record.backend_pid,
        _is_transaction_closed,
        timeout=2.0,
    )
    elapsed_ms = (time.perf_counter() - disconnected_at) * 1_000
    return {
        "elapsed_ms": elapsed_ms,
        "active_before_disconnect": True,
        "transaction_closed": _is_transaction_closed(clean_snapshot),
        "control_query_succeeded": control_query_succeeded,
        "run_status": record.status,
    }


async def measure_socket_disconnect(
    *, warmups: int, repetitions: int
) -> dict[str, Any]:
    application_name = f"sqlplus_s1b3_asgi_{uuid.uuid4().hex[:8]}"
    controller = RuntimeController(application_name)
    app = create_app(controller)
    port = _reserve_tcp_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="critical",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    server.capture_signals = contextlib.nullcontext
    server_task = asyncio.create_task(server.serve())
    observer = await _observer()
    try:
        await _wait_uvicorn_started(server)
        for _ in range(warmups):
            await _socket_sample(controller, observer, port)
        samples = [
            await _socket_sample(controller, observer, port) for _ in range(repetitions)
        ]
        timings = [sample["elapsed_ms"] for sample in samples]
        return {
            "client": "raw_tcp_socket",
            "warmups": warmups,
            "repetitions": repetitions,
            **_timing_summary(timings),
            "all_active_before_disconnect": all(
                sample["active_before_disconnect"] for sample in samples
            ),
            "all_transactions_closed": all(
                sample["transaction_closed"] for sample in samples
            ),
            "all_control_queries_succeeded": all(
                sample["control_query_succeeded"] for sample in samples
            ),
            "all_run_status_cancelled": all(
                sample["run_status"] == "cancelled" for sample in samples
            ),
        }
    finally:
        server.should_exit = True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(server_task, timeout=10.0)
        if not server_task.done():
            server_task.cancel()
            await asyncio.gather(server_task, return_exceptions=True)
        await observer.close()


def _sync_http_request(port: int, path: str) -> tuple[int, bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
        sock.sendall(
            (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
        )
        response = bytearray()
        while True:
            block = sock.recv(4_096)
            if not block:
                break
            response.extend(block)
    status = int(bytes(response).split(b"\r\n", 1)[0].split()[1])
    return status, bytes(response)


def _sync_open_stream(port: int, token: str) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5.0)
    sock.sendall(
        (
            f"GET /stream?token={token} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Connection: keep-alive\r\n\r\n"
        ).encode()
    )
    response = bytearray()
    while b'"type": "header"' not in response:
        block = sock.recv(4_096)
        if not block:
            sock.close()
            raise AssertionError("shutdown stream ended before header")
        response.extend(block)
    return sock


def _decode_http_json(response: bytes) -> dict[str, Any]:
    _, body = response.split(b"\r\n\r\n", 1)
    return json.loads(body)


def _wait_sync_active(backend_pid: int, marker: str) -> bool:
    with psycopg.connect(_observer_conninfo(), autocommit=True) as connection:
        deadline = time.perf_counter() + 3.0
        while time.perf_counter() < deadline:
            row = connection.execute(
                """
                SELECT state, xact_start IS NOT NULL, query
                FROM pg_stat_activity
                WHERE pid = %s
                """,
                (backend_pid,),
            ).fetchone()
            if (
                row
                and row[0] in {"active", "fastpath function call"}
                and row[1]
                and marker in row[2]
            ):
                return True
            time.sleep(0.01)
    return False


def probe_graceful_shutdown(*, drain_seconds: float) -> dict[str, Any]:
    port = _reserve_tcp_port()
    token = uuid.uuid4().hex
    server_script = Path(__file__).with_name("server_process.py")
    with tempfile.TemporaryDirectory(prefix="sqlplus-s1b3-") as temp_dir:
        result_file = Path(temp_dir) / "shutdown.json"
        command = [
            sys.executable,
            str(server_script),
            "--port",
            str(port),
            "--drain-seconds",
            str(drain_seconds),
            "--result-file",
            str(result_file),
        ]
        creation_flags = 0
        if os.name == "nt":
            creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP
        process = subprocess.Popen(
            command,
            cwd=server_script.parent,
            env={**os.environ, "PYTHONUTF8": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            creationflags=creation_flags,
        )
        stream_socket: socket.socket | None = None
        try:
            deadline = time.perf_counter() + 10.0
            while time.perf_counter() < deadline:
                if process.poll() is not None:
                    output = process.stdout.read() if process.stdout else ""
                    raise AssertionError(f"server exited during startup: {output}")
                try:
                    status, _ = _sync_http_request(port, "/health")
                    if status == 200:
                        break
                except OSError:
                    time.sleep(0.02)
            else:
                raise AssertionError("server process did not become ready")

            stream_socket = _sync_open_stream(port, token)
            status_data: dict[str, Any] | None = None
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline:
                status, response = _sync_http_request(port, f"/status/{token}")
                if status == 200:
                    status_data = _decode_http_json(response)
                    if status_data["fetch_started"]:
                        break
                time.sleep(0.01)
            if not status_data or not status_data["backend_pid"]:
                raise AssertionError("shutdown run did not expose backend pid")
            active_before_signal = _wait_sync_active(
                status_data["backend_pid"], f"sqlplus_stream_{token}"
            )
            if not active_before_signal:
                raise AssertionError("shutdown query was not active before signal")

            signal_started = time.perf_counter()
            if os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
                signal_name = "CTRL_BREAK_EVENT"
            else:
                process.send_signal(signal.SIGTERM)
                signal_name = "SIGTERM"

            new_request_status = 0
            process_alive_at_503 = False
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline:
                if process.poll() is not None:
                    break
                try:
                    new_request_status, _ = _sync_http_request(
                        port, f"/stream?token={uuid.uuid4().hex}"
                    )
                    if new_request_status == 503:
                        process_alive_at_503 = process.poll() is None
                        break
                except OSError:
                    pass
                time.sleep(0.02)

            output, _ = process.communicate(timeout=36.0)
            exit_s = time.perf_counter() - signal_started
            if process.returncode != 0:
                raise AssertionError(
                    f"server exited {process.returncode}: {output[-2_000:]}"
                )
            if not result_file.exists():
                raise AssertionError(f"server wrote no result: {output[-2_000:]}")
            server_result = json.loads(result_file.read_text(encoding="utf-8"))
            return {
                "configured_drain_s": drain_seconds,
                "signal": signal_name,
                "active_before_signal": active_before_signal,
                "new_request_status": new_request_status,
                "process_alive_at_503": process_alive_at_503,
                "run_status": server_result["runs"].get(token),
                "exit_s": round(exit_s, 4),
            }
        finally:
            if stream_socket is not None:
                stream_socket.close()
            if process.poll() is None:
                process.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=3.0)
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3.0)


async def run_server_process(
    *, port: int, drain_seconds: float, result_file: Path
) -> None:
    controller = RuntimeController(f"sqlplus_s1b3_shutdown_{uuid.uuid4().hex[:8]}")
    app = create_app(controller)
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="critical",
        access_log=False,
        lifespan="on",
        timeout_graceful_shutdown=4,
    )
    server = uvicorn.Server(config)
    server.capture_signals = contextlib.nullcontext
    loop = asyncio.get_running_loop()
    shutdown_task: asyncio.Task[None] | None = None

    async def drain_then_stop() -> None:
        await asyncio.sleep(drain_seconds)
        await controller.cancel_active("shutdown")
        await controller.wait_for_active_runs(timeout=4.0)
        result_file.write_text(
            json.dumps(
                {
                    "runs": {
                        token: record.status
                        for token, record in controller.records.items()
                    }
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        server.should_exit = True

    def begin_shutdown() -> None:
        nonlocal shutdown_task
        if shutdown_task is None:
            controller.begin_drain()
            shutdown_task = asyncio.create_task(drain_then_stop())

    def signal_handler(signum: int, frame: Any) -> None:
        loop.call_soon_threadsafe(begin_shutdown)

    handled_signals = [signal.SIGTERM]
    if os.name == "nt":
        handled_signals.append(signal.SIGBREAK)
    previous_handlers = {
        handled_signal: signal.signal(handled_signal, signal_handler)
        for handled_signal in handled_signals
    }
    try:
        await server.serve()
        if shutdown_task is not None:
            await shutdown_task
    finally:
        for handled_signal, previous in previous_handlers.items():
            signal.signal(handled_signal, previous)

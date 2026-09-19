"""probe_ready classification with a fake pool (G8). No PostgreSQL needed."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest

from sqlplus.db import probe_ready

HEAD = "0001"
TIMEOUT_S = 0.2


class FakeSqlError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("fake sql error")
        self.sqlstate = sqlstate


class FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class FakeConnection:
    def __init__(
        self,
        rows: list[tuple[Any, ...]] | None = None,
        error: BaseException | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self._rows = rows or []
        self._error = error
        self._delay_s = delay_s

    async def execute(self, query: str) -> FakeCursor:
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        if self._error is not None:
            raise self._error
        return FakeCursor(self._rows)


class FakePool:
    def __init__(
        self,
        conn: FakeConnection | None = None,
        checkout_error: BaseException | None = None,
    ) -> None:
        self._conn = conn
        self._checkout_error = checkout_error

    @asynccontextmanager
    async def connection(self, timeout: float | None = None) -> AsyncIterator[Any]:
        if self._checkout_error is not None:
            raise self._checkout_error
        yield self._conn


def run_probe(pool: FakePool) -> tuple[str, str]:
    return asyncio.run(probe_ready(pool, TIMEOUT_S, HEAD))  # type: ignore[arg-type]


def test_rows_equal_to_head_are_ok() -> None:
    assert run_probe(FakePool(FakeConnection(rows=[(HEAD,)]))) == ("ok", "ok")


@pytest.mark.parametrize(
    "rows",
    [[("deadbeef",)], [(HEAD,), ("deadbeef",)]],
    ids=["other", "head-and-other"],
)
def test_read_revision_other_than_head_is_mismatch(
    rows: list[tuple[Any, ...]],
) -> None:
    assert run_probe(FakePool(FakeConnection(rows=rows))) == ("ok", "mismatch")


def test_zero_rows_is_missing() -> None:
    assert run_probe(FakePool(FakeConnection(rows=[]))) == ("ok", "missing")


def test_undefined_table_is_missing() -> None:
    conn = FakeConnection(error=FakeSqlError("42P01"))
    assert run_probe(FakePool(conn)) == ("ok", "missing")


@pytest.mark.parametrize(
    "error",
    [
        FakeSqlError("42501"),
        FakeSqlError("57P01"),
        FakeSqlError("XX000"),
        psycopg.OperationalError("fake connection lost"),
    ],
    ids=["permission-denied", "admin-shutdown", "other-sql-error", "operational"],
)
def test_query_failure_after_checkout_is_unavailable(error: BaseException) -> None:
    conn = FakeConnection(error=error)
    assert run_probe(FakePool(conn)) == ("unavailable", "unknown")


def test_query_outliving_timeout_is_unavailable() -> None:
    conn = FakeConnection(rows=[(HEAD,)], delay_s=TIMEOUT_S * 10)
    assert run_probe(FakePool(conn)) == ("unavailable", "unknown")


def test_checkout_failure_is_unavailable() -> None:
    pool = FakePool(checkout_error=psycopg.OperationalError("fake checkout"))
    assert run_probe(pool) == ("unavailable", "unknown")

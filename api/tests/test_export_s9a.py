"""S9a: CSV export of a published revision under its own budget and rights."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import socket
import statistics
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from time import monotonic, sleep
from uuid import UUID

import psutil
import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_run_s3b5 import _socket_server
from test_targets_s2c2 import _northwind_password

from sqlplus.app import TRACE_HEADER, create_app
from sqlplus.execution import RunRow, resolve_budget
from sqlplus.execution.admission import StreamError
from sqlplus.execution.stream import CsvStream, csv_header, csv_record
from sqlplus.execution.target import (
    OutputColumn,
    ResultColumn,
    build_data_wrapper,
    describe_query,
    open_data_cursor,
    server_cursor_name,
    target_transaction,
)
from sqlplus.passwords import Passwords
from sqlplus.sqlcheck import validate_sql

PASSWORD = "s9a-test-password"
BASE_URL = "https://testserver"
CSV_TYPE = "text/csv; charset=utf-8"
JSON_TYPE = "application/json; charset=utf-8"
NDJSON_TYPE = "application/x-ndjson; charset=utf-8"
MARKER = "…[truncated]"
MIB = 1024 * 1024
TRACE = UUID("12345678-1234-5678-1234-567812345678")
SERIES_SQL = "SELECT n::integer AS id FROM generate_series(1, 10) AS n"
# Row 1 holds a value of every type, row 2 an empty string, row 3 only NULLs.
TYPES_SQL = (
    "SELECT n::integer AS id, "
    "(CASE WHEN n = 1 THEN -7 END)::smallint AS small, "
    "(CASE WHEN n = 1 THEN 9223372036854775807 END)::bigint AS big, "
    "(CASE WHEN n = 1 THEN 0.0000001 END)::numeric AS amount, "
    "(CASE WHEN n = 1 THEN 1e21 END)::double precision AS ratio, "
    "(CASE WHEN n = 1 THEN 1.5 END)::real AS share, "
    "(CASE WHEN n = 1 THEN true END)::boolean AS flag, "
    "(CASE WHEN n = 1 THEN DATE '2026-09-27' END)::date AS day, "
    "(CASE WHEN n = 1 THEN TIMESTAMP '2026-09-27 01:02:03.5' END)::timestamp "
    "AS moment, "
    "(CASE WHEN n = 1 THEN TIMESTAMPTZ '2026-09-27 01:02:03+03' END)::timestamptz "
    "AS instant, "
    "(CASE WHEN n = 1 THEN '12345678-1234-5678-1234-567812345678' END)::uuid "
    "AS token, "
    "(CASE WHEN n = 1 THEN decode('00ff10', 'hex') END)::bytea AS raw, "
    '(CASE WHEN n = 1 THEN \'{"a": [1, "x,y"]}\' END)::jsonb AS doc, '
    "(CASE WHEN n = 1 THEN ARRAY['a', 'b c', NULL, 'q\"t'] END)::text[] AS tags, "
    "(CASE WHEN n = 1 THEN ARRAY[1, 2, 3] END)::integer[] AS nums, "
    "(CASE WHEN n = 1 THEN 'line1' || chr(13) || chr(10) || 'say \"hi\", ok' "
    "WHEN n = 2 THEN '' END)::text AS note "
    "FROM generate_series(1, 3) AS n"
)
TYPES_LABELS = {"id": "ID", "amount": "Сумма, руб.", "note": 'Note "x"'}
TYPES_CSV = (
    'ID,small,big,"Сумма, руб.",ratio,share,flag,day,moment,instant,token,raw,doc,'
    'tags,nums,"Note ""x"""\r\n'
    "1,'-7,9223372036854775807,0.0000001,1e+21,1.5,true,2026-09-27,"
    "2026-09-27T01:02:03.500000,2026-09-26T22:02:03.000000Z,"
    "12345678-1234-5678-1234-567812345678,\\x00ff10,"
    '"{""a"": [1, ""x,y""]}","{a,""b c"",NULL,""q\\""t""}","{1,2,3}",'
    '"line1\r\nsay ""hi"", ok"\r\n'
    "2" + "," * 14 + ',""\r\n'
    "3" + "," * 15 + "\r\n"
)
FORMULA_SQL = (
    "SELECT n::integer AS id, "
    "(ARRAY['=1+1', '+1', '-1', '@SUM(A1)', 'a=1'])[n]::text AS cell, "
    "(-n)::integer AS negative, (-n * 1.5)::numeric AS amount, "
    "(ARRAY['=secret', '+secret', '-secret', '@secret', 'plain'])[n]::text "
    "AS hidden_value FROM generate_series(1, 5) AS n"
)
DELIMITER_SQL = (
    "SELECT n::integer AS id, (ARRAY['a;=1+1', 'x' || chr(9) || '-1', "
    "'a' || chr(10) || '\"@x;b', 'a;b'])[n]::text AS cell "
    "FROM generate_series(1, 4) AS n"
)
SENTINEL_SQL = (
    "SELECT 1::integer AS id, 'open-sentinel'::text AS plain, "
    "'pii-sentinel'::text AS pii, 'secret-sentinel'::text AS secret"
)
# The volatile cell is computed after the inner sort, one fetched row at a
# time: the first row comes at once, the second one fails or sleeps.
FAILS_AT_600_SQL = (
    "SELECT n::integer AS id, (10 / (600 - n) + (random() * 0)::integer)::integer "
    "AS v FROM generate_series(1, 1000) AS n ORDER BY id"
)
SLOW_FIRST_ROW_SQL = (
    "SELECT 1::integer AS id, 'slow'::text AS note FROM (SELECT pg_sleep(15)) AS delay"
)
SLOW_SECOND_ROW_SQL = (
    "SELECT n::integer AS id, (CASE WHEN n > 1 THEN (pg_sleep(15) IS NULL)::text "
    "ELSE 'fast' END)::text AS note FROM generate_series(1, 3) AS n ORDER BY id"
)


@dataclass(frozen=True)
class _Report:
    slug: str
    report_id: int
    revision_id: int
    sql_hash: str


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S9A", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url=BASE_URL, raise_server_exceptions=False
    ) as value:
        yield value


@pytest.fixture
def outcomes(monkeypatch: pytest.MonkeyPatch) -> list:
    """Terminal outcomes a stream over a fake assist pool would have written."""
    import sqlplus.execution.stream as stream_module

    written: list = []

    async def finish(_connection, trace_id, outcome):
        written.append(outcome)
        return trace_id, outcome.status, outcome.completeness

    monkeypatch.setattr(stream_module, "finish_run_async", finish)
    return written


@pytest.fixture
def fetch_sizes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Sizes of every fetch the application asks of the target cursor."""
    import sqlplus.execution.stream as stream_module

    sizes: list[int] = []
    open_cursor = stream_module.open_data_cursor_async

    async def tracked(*args):
        cursor = await open_cursor(*args)

        class Tracked:
            async def fetchmany(self, size):
                sizes.append(size)
                return await cursor.fetchmany(size)

            async def close(self):
                await cursor.close()

        return Tracked()

    monkeypatch.setattr(stream_module, "open_data_cursor_async", tracked)
    return sizes


def _user(url: str, login: str, role: str = "viewer") -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _login(client, login: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _grant(
    url: str,
    report_id: int,
    *,
    user_id: int | None = None,
    role: str | None = None,
    view: bool = False,
    pii: bool = False,
    export: bool = False,
) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, role, can_view, "
            "can_view_pii, can_export) VALUES (%s, %s, %s, %s, %s, %s)",
            (report_id, user_id, role, view, pii, export),
        )


def _seed(
    url: str,
    *,
    owner_id: int,
    slug: str,
    sql_text: str,
    parameters: Sequence[tuple[str, str]] = (),
    samples: Mapping[str, object] | None = None,
    viewers: Sequence[int] = (),
    exporters: Sequence[int] = (),
    pii_exporters: Sequence[int] = (),
    export_allowed: bool = True,
    export_budget: Mapping[str, int] | None = None,
    sensitivity: Mapping[str, str] | None = None,
    labels: Mapping[str, str] | None = None,
    fingerprint: str | None = None,
) -> _Report:
    """One published report with one sealed revision on the northwind target.

    A column is labelled with its name unless `labels` says otherwise.
    """
    host, port = target_host_port()
    tokenized = validate_sql(sql_text, dict(parameters))
    with psycopg.connect(
        f"postgresql://northwind_ro@{host}:{port}/northwind",
        password=_northwind_password(),
    ) as target:
        descriptor = describe_query(target, tokenized.bind_sql, dict(samples or {}))
    assert descriptor.columns[0].name == "id"
    sql_hash = hashlib.sha256(sql_text.encode()).hexdigest()
    with psycopg.connect(url) as conn:
        connection_row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload, max_concurrency) "
            "VALUES (%s, %s, %s, 'northwind', 'northwind_ro', 'env', "
            "%s, 1) RETURNING id",
            (slug, host, port, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S9A"})),
        ).fetchone()
        assert connection_row is not None
        report_row = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (int(connection_row[0]), slug, slug, owner_id),
        ).fetchone()
        assert report_row is not None
        report_id = int(report_row[0])
        revision_row = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, seal_idempotency_key, "
            "source_draft_version, sql_text, sql_hash, bind_sql, visualization, "
            "sort_contract, budget, export_budget, export_allowed, "
            "param_contract_hash, schema_fingerprint, sealed_by) "
            "VALUES (%s, 1, %s, 1, %s, %s, %s, 'table', %s, %s, %s, %s, "
            "%s, %s, %s) RETURNING id",
            (
                report_id,
                slug,
                sql_text,
                sql_hash,
                tokenized.bind_sql,
                Jsonb(
                    [
                        {
                            "column": "id",
                            "direction": "asc",
                            "nulls": "last",
                            "tie_breaker": True,
                        }
                    ]
                ),
                Jsonb({}),
                Jsonb(dict(export_budget or {})),
                export_allowed,
                "a" * 64,
                fingerprint or descriptor.fingerprint,
                owner_id,
            ),
        ).fetchone()
        assert revision_row is not None
        revision_id = int(revision_row[0])
        for position, column in enumerate(descriptor.columns):
            level = (sensitivity or {}).get(column.name, "none")
            conn.execute(
                "INSERT INTO revision_column (revision_id, name, pg_type, label, "
                "format, visible, sortable, is_key, is_link_trigger, sensitivity, "
                "position) VALUES (%s, %s, %s, %s, %s, true, %s, %s, false, %s, %s)",
                (
                    revision_id,
                    column.name,
                    column.pg_type,
                    (labels or {}).get(column.name, column.name),
                    Jsonb({"kind": "plain"}),
                    level == "none",
                    position == 0,
                    level,
                    position,
                ),
            )
        for position, (name, pg_type) in enumerate(parameters):
            conn.execute(
                "INSERT INTO revision_parameter (revision_id, name, pg_type, "
                "ui_type, required, position) VALUES (%s, %s, %s, %s, true, %s)",
                (
                    revision_id,
                    name,
                    pg_type,
                    "text" if pg_type == "text" else "number",
                    position,
                ),
            )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (revision_id, report_id),
        )
    for user_id in viewers:
        _grant(url, report_id, user_id=user_id, view=True)
    for user_id in exporters:
        _grant(url, report_id, user_id=user_id, view=True, export=True)
    for user_id in pii_exporters:
        _grant(url, report_id, user_id=user_id, view=True, pii=True, export=True)
    return _Report(slug, report_id, revision_id, sql_hash)


def _exporter(url: str, slug: str, sql_text: str, **options) -> _Report:
    """A report of `s9a-owner` that `s9a-exporter` may view and export."""
    with psycopg.connect(url) as conn:
        users = dict(
            conn.execute(
                "SELECT login, id FROM app_user WHERE login IN "
                "('s9a-owner', 's9a-exporter')"
            ).fetchall()
        )
    owner_id = users.get("s9a-owner") or _user(url, "s9a-owner", "author")
    exporter_id = users.get("s9a-exporter") or _user(url, "s9a-exporter")
    return _seed(
        url,
        owner_id=owner_id,
        slug=slug,
        sql_text=sql_text,
        exporters=[exporter_id],
        **options,
    )


def _export(client, slug: str, headers: Mapping[str, str], **body):
    return client.post(
        f"/api/v1/reports/{slug}/export",
        json={"parameters": {}, **body},
        headers=headers,
    )


def _csv(response) -> list[list[str]]:
    """The body read as RFC 4180 records."""
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == CSV_TYPE
    text = response.content.decode("utf-8")
    return list(csv.reader(io.StringIO(text, newline="")))


def _status(client, response) -> dict[str, object]:
    status = client.get(f"/api/v1/runs/{response.headers[TRACE_HEADER]}")
    assert status.status_code == 200, status.text
    return status.json()


def _outcome(client, response) -> tuple[object, ...]:
    status = _status(client, response)
    return (
        status["kind"],
        status["status"],
        status["completeness"],
        status["error_class"],
        status["row_count"],
        status["byte_count"],
    )


def _refused(response, status: int, error_class: str) -> dict[str, object]:
    """A JSON envelope instead of a file: no CSV byte was sent."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == JSON_TYPE
    body = response.json()
    assert body["error_class"] == error_class
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    return body


def _run_count(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT count(*) FROM run").fetchone()
    assert row is not None
    return int(row[0])


def _wait(probe: Callable[[], object], seconds: float = 5.0) -> object:
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = probe()
        if value is not None:
            return value
        sleep(0.01)
    return None


def _record(
    values: Sequence[object],
    types: Sequence[str],
    cell_cap: int = 65536,
    masked: Sequence[int] = (),
) -> tuple[bytes, list[int]]:
    columns = tuple(
        ResultColumn(str(index), pg_type, index in masked)
        for index, pg_type in enumerate(types)
    )
    return csv_record(values, columns, cell_cap)


def test_csv_text_of_every_type() -> None:
    record, cells = _record(
        (
            5,
            2**60,
            Decimal("1E+20"),
            Decimal("0.0000001"),
            0.1,
            1e21,
            True,
            False,
            date(2026, 9, 27),
            datetime(2026, 9, 27, 1, 2, 3, 500000),
            datetime(2026, 9, 27, 1, 2, 3, tzinfo=timezone(timedelta(hours=3))),
            UUID("12345678-1234-5678-1234-567812345678"),
            "\\x00ff",
            "{1,2}",
            '{"a":1}',
            "plain",
            None,
        ),
        (
            "integer",
            "bigint",
            "numeric",
            "numeric",
            "double precision",
            "double precision",
            "boolean",
            "boolean",
            "date",
            "timestamp",
            "timestamptz",
            "uuid",
            "bytea",
            "integer[]",
            "jsonb",
            "text",
            "text",
        ),
    )
    assert cells == []
    assert record.decode() == (
        "5,1152921504606846976,100000000000000000000,0.0000001,0.1,1e+21,"
        "true,false,2026-09-27,2026-09-27T01:02:03.500000,"
        "2026-09-26T22:02:03.000000Z,12345678-1234-5678-1234-567812345678,"
        '\\x00ff,"{1,2}","{""a"":1}",plain,\r\n'
    )


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("plain", "plain"),
        ("a,b", '"a,b"'),
        ('say "hi"', '"say ""hi"""'),
        ("line\nbreak", '"line\nbreak"'),
        ("cr\rhere", '"cr\rhere"'),
        ("", '""'),
        (" padded ", " padded "),
        ("=1+1", "'=1+1"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("a=1", "a=1"),
        (" =1", " =1"),
        ('=HYPERLINK("x","y")', '"\'=HYPERLINK(""x"",""y"")"'),
        # A reader that splits on `;`, TAB, CR or LF starts a cell there.
        ("a;=1+1", "a;'=1+1"),
        ("b;=1+1;c", "b;'=1+1;c"),
        ("a;-2+3", "a;'-2+3"),
        ("x\t+1", "x\t'+1"),
        ("\t=1+1", "\t'=1+1"),
        ("a\n=1+1;x", '"a\n\'=1+1;x"'),
        ("a\r\n-1", '"a\r\n\'-1"'),
        ("a\r=1", '"a\r\'=1"'),
        ("a\n@x", '"a\n\'@x"'),
        # Such a cell drops one leading quote of its own: the guard goes past.
        ('a;"=1+1;b', '"a;""\'=1+1;b"'),
        ('a;""@x', '"a;""""\'@x"'),
        ("a;b", "a;b"),
        ("a; =1", "a; =1"),
        ("a,=1", '"a,=1"'),
        ('"=1', '"""=1"'),
    ],
)
def test_csv_field_guard_and_quoting(text: str, field: str) -> None:
    record, cells = _record((text, 7), ("text", "integer"))
    assert record == f"{field},7\r\n".encode()
    assert cells == []


def test_csv_cell_cap_counts_the_guard_and_precedes_quoting() -> None:
    record, cells = _record(("=" + "x" * 40,), ("text",), cell_cap=20)
    assert record.decode() == "'=xxxx" + MARKER + "\r\n"
    assert len(record) == 20 + 2
    assert cells == [0]
    # The apostrophe is the twentieth byte: the cell still fits.
    record, cells = _record(("=" + "x" * 18,), ("text",), cell_cap=20)
    assert record.decode() == "'=" + "x" * 18 + "\r\n"
    assert cells == []
    # One byte more and it is the apostrophe that makes the cell too long.
    assert _record(("=" + "x" * 19,), ("text",), cell_cap=20)[1] == [0]
    assert _record(("x" * 20,), ("text",), cell_cap=20)[1] == []
    # Quoting comes last: twenty quotes fit the cap and are then doubled.
    record, cells = _record(('"' * 20,), ("text",), cell_cap=20)
    assert record == b'"' + b'""' * 20 + b'"\r\n'
    assert cells == []
    # A value that is not text is never cut in the middle.
    record, cells = _record(
        ("{" + "1," * 30 + "1}", "\\x" + "ab" * 30, Decimal(10) ** 30, -(10**30)),
        ("integer[]", "bytea", "numeric", "numeric"),
        cell_cap=20,
    )
    assert record.decode() == ",".join([MARKER] * 4) + "\r\n"
    assert cells == [0, 1, 2, 3]


def test_csv_record_masks_before_text_and_refuses_a_broken_row() -> None:
    record, cells = _record(
        ("=secret", None, "raw"), ("text", "integer", "text"), masked=(0, 1)
    )
    assert record == b"***,***,raw\r\n"
    assert cells == []
    for row, types in (
        (("a", "b"), ("text",)),
        (("x",), ("integer",)),
        ((float("nan"),), ("double precision",)),
        ((5,), ("bytea",)),
        ((["a"],), ("text[]",)),
    ):
        with pytest.raises(StreamError) as error:
            _record(row, types)
        assert error.value.error_class == "driver"


def test_csv_lone_null_is_not_a_blank_line() -> None:
    assert _record((None,), ("text",))[0] == b'""\r\n'
    assert _record((None, None), ("text", "text"))[0] == b",\r\n"
    assert _record(("", None), ("text", "text"))[0] == b'"",\r\n'


def test_csv_header_guards_caps_and_marks_the_bom() -> None:
    assert (
        csv_header(["id", "=cmd", "+cmd", "-cmd", "@cmd", "a,b"], 65536, False)
        == b"id,'=cmd,'+cmd,'-cmd,'@cmd,\"a,b\"\r\n"
    )
    assert csv_header(["id"], 65536, True) == b"\xef\xbb\xbfid\r\n"
    assert csv_header(["=" + "я" * 40], 20, False).decode() == "'=яя" + MARKER + "\r\n"


class _Cursor:
    def __init__(self, rows: Sequence[tuple], fail_on_fetch: int | None) -> None:
        self.rows = list(rows)
        self.sizes: list[int] = []
        self.fail_on_fetch = fail_on_fetch

    async def fetchmany(self, size: int) -> list[tuple]:
        self.sizes.append(size)
        if len(self.sizes) == self.fail_on_fetch:
            raise psycopg.DataError("failed fetch")
        result, self.rows = self.rows[:size], self.rows[size:]
        return result


class _Pool:
    @asynccontextmanager
    async def connection(self):
        yield object()


async def _drain(
    rows: Sequence[tuple], budget, *, fail_on_fetch: int | None = None
) -> tuple[list[bytes], list[int]]:
    """Chunks of one CSV stream over fake rows, opened the way the preflight does."""
    cursor = _Cursor(rows, fail_on_fetch)
    now = datetime.now(UTC)
    current = monotonic()
    stream = CsvStream(
        run=RunRow(TRACE, "running", now, now + timedelta(seconds=20), "a" * 64),
        budget=budget,
        assist_pool=_Pool(),
        stack=AsyncExitStack(),
        cursor=cursor,
        columns=(
            ResultColumn("id", "integer", False),
            ResultColumn("v", "text", False),
        ),
        header=b"id,v\r\n",
        deadline=current + 5,
        started=current,
        prefetched=await cursor.fetchmany(1),
    )
    try:
        chunks = [chunk async for chunk in stream]
    finally:
        await stream.aclose()
    return chunks, cursor.sizes


def test_csv_stream_sends_a_chunk_per_fetch_and_no_trailer(outcomes: list) -> None:
    budget = resolve_budget("export", revision_budget={"row_cap": 1000})
    rows = [(n, "x") for n in range(1, 1201)]
    chunks, sizes = asyncio.run(_drain(rows, budget))
    # The preflight row, then batches of 500 up to row_cap + 1 rows in all.
    assert sizes == [1, 500, 500]
    assert [chunk.count(b"\r\n") for chunk in chunks] == [1, 1, 500, 499]
    body = b"".join(chunks)
    assert body.endswith(b"999,x\r\n1000,x\r\n")
    outcome = outcomes[-1]
    assert (outcome.status, outcome.completeness) == ("succeeded", "truncated")
    assert (outcome.row_count, outcome.byte_count) == (1000, len(body))


def test_csv_stream_bounds_a_chunk_of_wide_rows(outcomes: list) -> None:
    rows = [(n, "w" * 1000) for n in range(1, 301)]
    chunks, sizes = asyncio.run(_drain(rows, resolve_budget("export")))
    assert sizes == [1, 500, 500]
    assert len(chunks) > 5
    assert max(len(chunk) for chunk in chunks) < 64 * 1024 + 1100
    assert sum(chunk.count(b"\r\n") for chunk in chunks) == 301
    outcome = outcomes[-1]
    assert (outcome.status, outcome.completeness) == ("succeeded", "complete")
    assert (outcome.row_count, outcome.byte_count) == (300, sum(map(len, chunks)))


def test_csv_stream_counts_only_the_rows_it_sent(outcomes: list) -> None:
    budget = resolve_budget("export")
    # The third fetch fails: the file stops after the rows already sent.
    rows = [(n, "x") for n in range(1, 1201)]
    chunks, sizes = asyncio.run(_drain(rows, budget, fail_on_fetch=3))
    assert sizes == [1, 500, 500]
    assert [chunk.count(b"\r\n") for chunk in chunks] == [1, 1, 500]
    outcome = outcomes[-1]
    assert (outcome.status, outcome.error_class) == ("failed", "driver")
    assert (outcome.row_count, outcome.byte_count) == (501, sum(map(len, chunks)))
    # A row that cannot be serialized: the rows of its batch were not sent yet.
    broken = [(1, "x"), (2, "x"), ("three", "x"), (4, "x")]
    chunks, _sizes = asyncio.run(_drain(broken, budget))
    assert chunks == [b"id,v\r\n", b"1,x\r\n"]
    outcome = outcomes[-1]
    assert (outcome.status, outcome.error_class) == ("failed", "driver")
    assert (outcome.row_count, outcome.byte_count) == (1, 11)


def test_csv_stream_of_an_empty_source_is_the_header(outcomes: list) -> None:
    chunks, sizes = asyncio.run(_drain([], resolve_budget("export")))
    assert chunks == [b"id,v\r\n"]
    assert sizes == [1]
    outcome = outcomes[-1]
    assert (outcome.status, outcome.completeness) == ("succeeded", "complete_empty")
    assert (outcome.row_count, outcome.byte_count) == (0, 6)


def test_csv_stream_stops_before_the_row_over_byte_cap(outcomes: list) -> None:
    # The header is 6 bytes and every row is 5: three rows are 21 bytes.
    rows = [(n, "x") for n in range(1, 6)]
    tight = replace(resolve_budget("export"), byte_cap=25)
    chunks, _sizes = asyncio.run(_drain(rows, tight))
    assert b"".join(chunks) == b"id,v\r\n1,x\r\n2,x\r\n3,x\r\n"
    outcome = outcomes[-1]
    assert (outcome.status, outcome.completeness) == ("succeeded", "truncated")
    assert (outcome.row_count, outcome.byte_count) == (3, 21)
    exact = replace(resolve_budget("export"), byte_cap=31)
    chunks, _sizes = asyncio.run(_drain(rows, exact))
    outcome = outcomes[-1]
    assert (outcome.status, outcome.completeness) == ("succeeded", "complete")
    assert (outcome.row_count, outcome.byte_count) == (5, 31)


def test_export_wrapper_sends_hex_and_postgres_array_text() -> None:
    require_postgres()
    host, port = target_host_port()
    source = (
        "SELECT decode('00ff10', 'hex')::bytea AS raw, "
        "ARRAY[1, 2, 3]::integer[] AS nums, "
        "ARRAY['a', 'b c', NULL]::text[] AS tags, "
        "decode(repeat('ab', 40), 'hex')::bytea AS wide, "
        "ARRAY(SELECT generate_series(1, 40))::integer[] AS many, "
        "'hidden'::text AS secret"
    )
    budget = replace(resolve_budget("export"), cell_cap=16)
    with psycopg.connect(
        f"host={host} port={port} dbname=northwind user=northwind_ro",
        password=_northwind_password(),
        autocommit=True,
    ) as target:
        # The hex form of the export does not follow the session setting.
        target.execute("SET bytea_output = 'escape'")
        descriptor = describe_query(target, source, {})
        columns = [
            OutputColumn(column.name, True, "none" if index < 5 else "secret")
            for index, column in enumerate(descriptor.columns)
        ]
        wrapper = build_data_wrapper(
            source, descriptor, columns, (), budget, csv_text=True
        )
        with target_transaction(target, budget, TRACE):
            cursor = open_data_cursor(target, TRACE, wrapper)
            row = cursor.fetchmany(1)[0]
            cursor.close()
    assert row == (
        "\\x00ff10",
        "{1,2,3}",
        '{a,"b c",NULL}',
        "\\x" + "ab" * 7 + "a",
        "{1,2,3,4,5,6,7,8,",
        None,
    )
    assert [column.pg_type for column in wrapper.columns] == [
        "bytea",
        "integer[]",
        "text[]",
        "bytea",
        "integer[]",
        "text",
    ]
    record, cells = csv_record(row, wrapper.columns, budget.cell_cap)
    assert record.decode() == (
        f'\\x00ff10,"{{1,2,3}}","{{a,""b c"",NULL}}",{MARKER},{MARKER},***\r\n'
    )
    assert cells == [3, 4]


def test_export_streams_csv_of_the_published_revision(
    db_url: str, client: TestClient
) -> None:
    report = _exporter(db_url, "s9a-types", TYPES_SQL, labels=TYPES_LABELS)
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-types", headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == CSV_TYPE
    assert response.content == TYPES_CSV.encode("utf-8")
    assert _csv(response)[1][-1] == 'line1\r\nsay "hi", ok'
    status = _status(client, response)
    assert _outcome(client, response) == (
        "export",
        "succeeded",
        "complete",
        None,
        3,
        len(response.content),
    )
    # The run is the published revision the view runs, not a draft.
    assert status["revision_id"] == str(report.revision_id)
    assert status["draft_id"] is None
    assert status["sql_hash"] == report.sql_hash
    with_bom = _export(client, "s9a-types", headers, bom=True)
    assert with_bom.content == b"\xef\xbb\xbf" + TYPES_CSV.encode("utf-8")
    assert _outcome(client, with_bom)[-2:] == (3, len(with_bom.content))
    assert _export(client, "s9a-types", headers, bom=False).content == response.content


def test_export_needs_can_export_and_export_allowed(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s9a-owner", "author")
    exporter_id = _user(db_url, "s9a-exporter")
    viewer_id = _user(db_url, "s9a-viewer")
    stranger_id = _user(db_url, "s9a-stranger")
    opened = _seed(
        db_url,
        owner_id=owner_id,
        slug="s9a-open",
        sql_text=SERIES_SQL,
        viewers=[viewer_id],
        exporters=[exporter_id],
    )
    _seed(
        db_url,
        owner_id=owner_id,
        slug="s9a-closed",
        sql_text=SERIES_SQL,
        exporters=[exporter_id],
        export_allowed=False,
    )
    # `can_export` alone gives nothing: the guard asks for `can_view` first.
    _grant(db_url, opened.report_id, user_id=stranger_id, export=True)
    denials = []
    for login, slug in (
        ("s9a-viewer", "s9a-open"),
        ("s9a-stranger", "s9a-open"),
        ("s9a-exporter", "s9a-closed"),
        ("s9a-exporter", "s9a-absent"),
    ):
        headers = _login(client, login)
        body = _refused(_export(client, slug, headers), 403, "denied")
        body.pop("trace_id")
        denials.append(body)
    assert all(body == denials[0] for body in denials)
    assert _run_count(db_url) == 0
    assert client.app.state.target_pools.connect_counter.attempts == 0
    # The control differs from the first denial by the flag alone.
    headers = _login(client, "s9a-exporter")
    control = _export(client, "s9a-open", headers)
    assert _csv(control) == [["id"], *([str(n)] for n in range(1, 11))]
    assert _run_count(db_url) == 1
    _refused(
        client.post("/api/v1/reports/s9a-open/export", json={"parameters": {}}),
        403,
        "csrf",
    )
    # The viewer was refused the export, not the report.
    headers = _login(client, "s9a-viewer")
    view = client.post(
        "/api/v1/reports/s9a-open/run", json={"parameters": {}}, headers=headers
    )
    assert view.status_code == 200, view.text
    assert view.headers["content-type"] == NDJSON_TYPE
    _refused(_export(client, "s9a-open", headers), 403, "denied")
    # A role row adds the right to the user row that holds `can_view`.
    _grant(db_url, opened.report_id, role="viewer", export=True)
    assert _csv(_export(client, "s9a-open", headers)) == _csv(control)
    client.cookies.clear()
    _refused(_export(client, "s9a-open", headers), 401, "unauthenticated")


def test_export_refuses_what_is_not_an_export_request(
    db_url: str, client: TestClient
) -> None:
    _exporter(db_url, "s9a-strict", SERIES_SQL)
    headers = _login(client, "s9a-exporter")
    url = "/api/v1/reports/s9a-strict/export"
    for body in (
        {"parameters": {}, "unknown": 1},
        {"parameters": {}, "offset": 0},
        {"parameters": {}, "page_size": 100},
        {"parameters": {}, "timeout_ms": 1000},
        {"parameters": {}, "bom": 1},
        {"parameters": {}, "bom": None},
        {"parameters": {}, "bom": "true"},
        {"parameters": {}, "sort": [{"column": "id", "direction": "asc"}]},
        {"parameters": []},
        {"sort": []},
    ):
        _refused(client.post(url, json=body, headers=headers), 400, "invalid_request")
    _refused(
        client.post(url + "?bom=true", json={"parameters": {}}, headers=headers),
        400,
        "invalid_request",
    )
    _refused(
        client.post(url, content=b'{"parameters":{}}', headers=headers),
        400,
        "invalid_request",
    )
    unsortable = [{"column": "nope", "direction": "asc", "nulls": "last"}]
    _refused(
        _export(client, "s9a-strict", headers, sort=unsortable),
        400,
        "invalid_parameter",
    )
    assert _run_count(db_url) == 0
    # A parameter the revision does not declare fails its own run off the target.
    unknown = _export(client, "s9a-strict", headers, parameters={"nope": 1})
    _refused(unknown, 400, "invalid_parameter")
    assert _outcome(client, unknown) == (
        "export",
        "failed",
        None,
        "invalid_parameter",
        0,
        0,
    )
    assert client.app.state.target_pools.connect_counter.attempts == 0
    assert len(_csv(_export(client, "s9a-strict", headers))) == 11


def test_export_guards_formula_prefixes_in_header_and_data(
    db_url: str, client: TestClient
) -> None:
    _exporter(
        db_url,
        "s9a-formula",
        FORMULA_SQL,
        sensitivity={"hidden_value": "secret"},
        labels={
            "id": "safe",
            "cell": "=cmd",
            "negative": "+cmd",
            "amount": "-cmd",
            "hidden_value": "@cmd",
        },
    )
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-formula", headers)
    records = _csv(response)
    assert records[0] == ["safe", "'=cmd", "'+cmd", "'-cmd", "'@cmd"]
    # Numbers are guarded after their conversion to text; a mask is not.
    assert records[1:] == [
        ["1", "'=1+1", "'-1", "'-1.5", "***"],
        ["2", "'+1", "'-2", "'-3.0", "***"],
        ["3", "'-1", "'-3", "'-4.5", "***"],
        ["4", "'@SUM(A1)", "'-4", "'-6.0", "***"],
        ["5", "a=1", "'-5", "'-7.5", "***"],
    ]
    assert b"secret" not in response.content
    assert _outcome(client, response)[1:3] == ("succeeded", "complete")


def test_export_guards_formula_prefixes_after_a_delimiter(
    db_url: str, client: TestClient
) -> None:
    # Excel splits a CSV on the list separator of the locale, `;` in ru-RU,
    # and the text import on TAB; it ignores quotes inside such a cell.
    _exporter(
        db_url,
        "s9a-delimiter",
        DELIMITER_SQL,
        labels={"id": "safe", "cell": "a;=cmd"},
    )
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-delimiter", headers)
    assert _csv(response) == [
        ["safe", "a;'=cmd"],
        ["1", "a;'=1+1"],
        ["2", "x\t'-1"],
        ["3", "a\n\"'@x;b"],
        ["4", "a;b"],
    ]
    assert b'3,"a\n""\'@x;b"\r\n' in response.content
    assert _outcome(client, response)[1:3] == ("succeeded", "complete")


def test_export_masks_pii_and_secret(
    db_url: str, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    owner_id = _user(db_url, "s9a-owner", "author")
    exporter_id = _user(db_url, "s9a-exporter")
    pii_id = _user(db_url, "s9a-pii")
    _seed(
        db_url,
        owner_id=owner_id,
        slug="s9a-masked",
        sql_text=SENTINEL_SQL,
        exporters=[exporter_id],
        pii_exporters=[pii_id],
        sensitivity={"pii": "pii", "secret": "secret"},
    )
    headers = _login(client, "s9a-exporter")
    capsys.readouterr()
    masked = _export(client, "s9a-masked", headers)
    assert masked.content == b"id,plain,pii,secret\r\n1,open-sentinel,***,***\r\n"
    assert _outcome(client, masked)[1:3] == ("succeeded", "complete")
    logged = capsys.readouterr()
    # The log of this very run was captured, and it holds no masked value.
    assert masked.headers[TRACE_HEADER] in logged.out
    for sentinel in ("pii-sentinel", "secret-sentinel"):
        assert sentinel not in logged.out + logged.err
    # The mask is a right of the reader, not a property of the file.
    headers = _login(client, "s9a-pii")
    unmasked = _export(client, "s9a-masked", headers)
    assert unmasked.content == (
        b"id,plain,pii,secret\r\n1,open-sentinel,pii-sentinel,***\r\n"
    )


def test_export_counts_masked_bytes_against_byte_cap(
    db_url: str, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    owner_id = _user(db_url, "s9a-owner", "author")
    exporter_id = _user(db_url, "s9a-exporter")
    pii_id = _user(db_url, "s9a-pii")
    sql_text = "SELECT 1::integer AS id, repeat('p', 5000)::text AS pii"
    for slug, export_budget in (
        ("s9a-tight", {"byte_cap": 64}),
        ("s9a-clipped", {"byte_cap": 64, "cell_cap": 16}),
    ):
        _seed(
            db_url,
            owner_id=owner_id,
            slug=slug,
            sql_text=sql_text,
            exporters=[exporter_id],
            pii_exporters=[pii_id],
            sensitivity={"pii": "pii"},
            export_budget=export_budget,
        )
    headers = _login(client, "s9a-exporter")
    masked = _export(client, "s9a-tight", headers)
    assert masked.content == b"id,pii\r\n1,***\r\n"
    assert _outcome(client, masked)[1:] == ("succeeded", "complete", None, 1, 15)
    headers = _login(client, "s9a-pii")
    capsys.readouterr()
    refused = _export(client, "s9a-tight", headers)
    body = _refused(refused, 422, "byte_cap")
    assert body["details"] == {
        "message_key": "run.byte_cap_too_small",
        "retryable": False,
    }
    logged = capsys.readouterr()
    assert "ppp" not in refused.text + logged.out + logged.err
    assert _outcome(client, refused) == ("export", "failed", None, "byte_cap", 0, 0)
    # With a cell cap the raw value is bounded and the file is marked truncated.
    clipped = _export(client, "s9a-clipped", headers)
    assert clipped.content == f"id,pii\r\n1,pp{MARKER}\r\n".encode()
    assert _outcome(client, clipped)[1:] == ("succeeded", "truncated", None, 1, 28)


def test_export_byte_cap_preflight_outcomes(db_url: str, client: TestClient) -> None:
    # The header `id,note` is 9 bytes and every row here is 14.
    rows = "SELECT n::integer AS id, repeat('x', 10)::text AS note FROM "
    for slug, source, byte_cap in (
        ("s9a-cap-header", "generate_series(1, 9) AS n", 8),
        # A header that does not fit is refused even when no row follows it.
        ("s9a-cap-header-empty", "generate_series(1, 0) AS n", 8),
        ("s9a-cap-first", "generate_series(1, 9) AS n", 22),
        ("s9a-cap-one", "generate_series(1, 9) AS n", 23),
        ("s9a-cap-three", "generate_series(1, 9) AS n", 64),
        ("s9a-cap-all", "generate_series(1, 9) AS n", 135),
        ("s9a-cap-empty", "generate_series(1, 0) AS n", 9),
    ):
        _exporter(db_url, slug, rows + source, export_budget={"byte_cap": byte_cap})
    headers = _login(client, "s9a-exporter")
    for slug in ("s9a-cap-header", "s9a-cap-header-empty", "s9a-cap-first"):
        refused = _export(client, slug, headers)
        _refused(refused, 422, "byte_cap")
        assert _outcome(client, refused) == ("export", "failed", None, "byte_cap", 0, 0)
    for slug, count, completeness in (
        ("s9a-cap-one", 1, "truncated"),
        ("s9a-cap-three", 3, "truncated"),
        ("s9a-cap-all", 9, "complete"),
        ("s9a-cap-empty", 0, "complete_empty"),
    ):
        response = _export(client, slug, headers)
        expected = "id,note\r\n" + "".join(
            f"{n},xxxxxxxxxx\r\n" for n in range(1, count + 1)
        )
        assert response.content == expected.encode(), slug
        assert _outcome(client, response) == (
            "export",
            "succeeded",
            completeness,
            None,
            count,
            9 + 14 * count,
        )


def test_export_row_cap_is_the_export_budget(
    db_url: str, client: TestClient, fetch_sizes: list[int]
) -> None:
    _exporter(db_url, "s9a-rows", SERIES_SQL, export_budget={"row_cap": 3})
    three = "SELECT n::integer AS id FROM generate_series(1, 3) AS n"
    _exporter(db_url, "s9a-exact", three, export_budget={"row_cap": 3})
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-rows", headers)
    assert response.content == b"id\r\n1\r\n2\r\n3\r\n"
    assert _outcome(client, response)[1:] == ("succeeded", "truncated", None, 3, 13)
    # One row for the preflight, then the rest up to row_cap + 1.
    assert fetch_sizes == [1, 3]
    with psycopg.connect(db_url) as conn:
        budget = conn.execute(
            "SELECT budget FROM run WHERE trace_id = %s",
            (response.headers[TRACE_HEADER],),
        ).fetchone()
    assert budget is not None
    assert budget[0]["kind"] == "export"
    assert (budget[0]["row_cap"], budget[0]["result_cap"]) == (3, 3)
    assert (budget[0]["query_limit"], budget[0]["offset"]) == (4, 0)
    assert "page_size" not in budget[0]
    # The view of the same revision keeps its own budget.
    view = client.post(
        "/api/v1/reports/s9a-rows/run", json={"parameters": {}}, headers=headers
    )
    records = [json.loads(line) for line in view.content.splitlines()]
    assert [record["type"] for record in records] == [
        "header",
        *["row"] * 10,
        "trailer",
    ]
    assert records[-1]["completeness"] == "complete"
    # A source of exactly row_cap rows is complete: there is no row beyond it.
    fetch_sizes.clear()
    exact = _export(client, "s9a-exact", headers)
    assert exact.content == b"id\r\n1\r\n2\r\n3\r\n"
    assert _outcome(client, exact)[1:] == ("succeeded", "complete", None, 3, 13)
    assert fetch_sizes == [1, 3, 1]


def test_export_marks_a_clipped_cell_as_truncated(
    db_url: str, client: TestClient
) -> None:
    sql_text = (
        "SELECT n::integer AS id, repeat('я', 30)::text AS note, "
        "ARRAY(SELECT generate_series(1, 30))::integer[] AS nums "
        "FROM generate_series(1, 2) AS n"
    )
    _exporter(db_url, "s9a-cells", sql_text, export_budget={"cell_cap": 20})
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-cells", headers)
    assert _csv(response) == [
        ["id", "note", "nums"],
        ["1", "яяя" + MARKER, MARKER],
        ["2", "яяя" + MARKER, MARKER],
    ]
    assert _outcome(client, response)[1:5] == ("succeeded", "truncated", None, 2)


def test_export_applies_parameters_and_sort(db_url: str, client: TestClient) -> None:
    _exporter(
        db_url,
        "s9a-sorted",
        "SELECT n::integer AS id, (ARRAY['b', 'a', 'c'])[n]::text AS name "
        "FROM generate_series(1, :upto) AS n",
        parameters=[("upto", "integer")],
        samples={"upto": 3},
    )
    headers = _login(client, "s9a-exporter")
    by_name = [{"column": "name", "direction": "desc", "nulls": "last"}]
    response = _export(
        client, "s9a-sorted", headers, parameters={"upto": 3}, sort=by_name
    )
    assert response.content == b"id,name\r\n3,c\r\n1,b\r\n2,a\r\n"
    assert _export(client, "s9a-sorted", headers, parameters={"upto": 2}).content == (
        b"id,name\r\n1,b\r\n2,a\r\n"
    )
    _refused(_export(client, "s9a-sorted", headers), 400, "invalid_parameter")


def test_export_error_before_the_first_byte_is_json(
    db_url: str, client: TestClient
) -> None:
    _exporter(db_url, "s9a-drift", SERIES_SQL, fingerprint="0" * 64)
    _exporter(
        db_url,
        "s9a-broken",
        "SELECT n::integer AS id, (10 / (n - 1))::integer AS v "
        "FROM generate_series(1, 3) AS n",
    )
    headers = _login(client, "s9a-exporter")
    drift = _export(client, "s9a-drift", headers)
    _refused(drift, 409, "schema_drift")
    assert _outcome(client, drift) == ("export", "failed", None, "schema_drift", 0, 0)
    # The first row fails on the target: the preflight reports it, not a file.
    broken = _export(client, "s9a-broken", headers)
    _refused(broken, 502, "driver")
    assert _outcome(client, broken) == ("export", "failed", None, "driver", 0, 0)


def test_export_error_after_the_first_byte_leaves_a_partial_file(
    db_url: str, client: TestClient, fetch_sizes: list[int]
) -> None:
    _exporter(db_url, "s9a-partial", FAILS_AT_600_SQL)
    headers = _login(client, "s9a-exporter")
    response = _export(client, "s9a-partial", headers)
    # Row 600 fails in the third fetch: the file holds the rows sent before it.
    records = _csv(response)
    assert fetch_sizes == [1, 500, 500]
    assert [record[0] for record in records] == ["id", *map(str, range(1, 502))]
    assert response.content.endswith(b"\r\n")
    assert _outcome(client, response) == (
        "export",
        "failed",
        None,
        "driver",
        501,
        len(response.content),
    )


@pytest.mark.parametrize(
    ("sql_text", "sent", "rows"),
    [
        (SLOW_FIRST_ROW_SQL, b"", 0),
        (SLOW_SECOND_ROW_SQL, b"id,note\r\n1,fast\r\n", 1),
    ],
    ids=["before-the-first-byte", "after-the-first-row"],
)
def test_export_disconnect_cancels_the_run(
    db_url: str, sql_text: str, sent: bytes, rows: int
) -> None:
    import httpx2 as httpx

    report = _exporter(db_url, "s9a-slow", sql_text)
    app = create_app()
    with _socket_server(app) as (_server, _loop, port, _thread):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
            headers = _login(client, "s9a-exporter")
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            body = b'{"parameters":{}}'
            received = b""
            with (
                socket.create_connection(("127.0.0.1", port), timeout=5) as raw,
                psycopg.connect(db_url, autocommit=True) as assist,
                psycopg.connect(require_postgres(), autocommit=True) as admin,
            ):
                raw.settimeout(5)
                raw.sendall(
                    b"POST /api/v1/reports/s9a-slow/export HTTP/1.1\r\n"
                    + f"Host: 127.0.0.1:{port}\r\n".encode()
                    + b"Content-Type: application/json\r\n"
                    + f"Cookie: __Host-sqlplus_session={cookie}\r\n".encode()
                    + f"X-CSRF-Token: {headers['X-CSRF-Token']}\r\n".encode()
                    + f"Content-Length: {len(body)}\r\n\r\n".encode()
                    + body
                )
                if sent:
                    # The stream is active: the header and the first row arrived.
                    while b"1,fast\r\n" not in received:
                        chunk = raw.recv(4096)
                        assert chunk, received
                        received += chunk
                    assert b"200 OK" in received
                    assert b"text/csv" in received
                    assert b"id,note\r\n" in received
                run = _wait(
                    lambda: assist.execute(
                        "SELECT trace_id FROM run WHERE revision_id = %s",
                        (report.revision_id,),
                    ).fetchone()
                )
                assert run is not None, "the run row was not created"
                trace_id = run[0]
                backend = _wait(
                    lambda: admin.execute(
                        "SELECT pid FROM pg_stat_activity WHERE query LIKE %s "
                        "AND state = 'active'",
                        (f"%{server_cursor_name(trace_id)}%",),
                    ).fetchone()
                )
                assert backend is not None, "the named fetch was not active"
                if not sent:
                    # The preflight has not answered: not one byte is on the wire.
                    raw.settimeout(0.3)
                    with pytest.raises(TimeoutError):
                        raw.recv(1)
                disconnected_at = monotonic()
                raw.shutdown(socket.SHUT_RDWR)
                # Only what reached the socket is counted in the run row.
                cancelled = ("cancelled", "cancelled", rows, len(sent))
                terminal = activity = None
                while monotonic() < disconnected_at + 5:
                    terminal = assist.execute(
                        "SELECT status, error_class, row_count, byte_count "
                        "FROM run WHERE trace_id = %s",
                        (trace_id,),
                    ).fetchone()
                    activity = admin.execute(
                        "SELECT state, xact_start FROM pg_stat_activity WHERE pid = %s",
                        (backend[0],),
                    ).fetchone()
                    if terminal == cancelled and (
                        activity is None
                        or (activity[0] != "active" and activity[1] is None)
                    ):
                        break
                    sleep(0.01)
                assert terminal == cancelled
                assert activity is None or (
                    activity[0] != "active" and activity[1] is None
                )
            status = client.get(
                f"/api/v1/runs/{trace_id}",
                headers={"Cookie": f"__Host-sqlplus_session={cookie}"},
            )
            assert status.status_code == 200, status.text
            assert (status.json()["status"], status.json()["error_class"]) == (
                "cancelled",
                "cancelled",
            )


def test_export_of_200000_rows_is_truncated_within_the_memory_bound(
    db_url: str,
) -> None:
    import httpx2 as httpx

    # 200 001 rows of about 290 bytes: the default row_cap ends the file, and
    # a server that kept the rows or the file would need more than the bound.
    _exporter(
        db_url,
        "s9a-large",
        "SELECT n::integer AS id, repeat('x', 280)::text AS payload "
        "FROM generate_series(1, 200001) AS n",
    )
    app = create_app()
    process = psutil.Process(os.getpid())
    with _socket_server(app) as (_server, _loop, port, _thread):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=120) as client:
            headers = _login(client, "s9a-exporter")
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            headers["Cookie"] = f"__Host-sqlplus_session={cookie}"
            assert client.get("/health/ready").status_code == 200
            assert _run_count(db_url) == 0
            baseline_samples = []
            for index in range(5):
                baseline_samples.append(process.memory_info().rss)
                if index < 4:
                    sleep(1)
            baseline = statistics.median(baseline_samples)
            samples = [process.memory_info().rss]
            done = threading.Event()

            def sample() -> None:
                while not done.wait(0.25):
                    samples.append(process.memory_info().rss)

            thread = threading.Thread(target=sample)
            thread.start()
            records = size = 0
            tail = b""
            try:
                with client.stream(
                    "POST",
                    "/api/v1/reports/s9a-large/export",
                    json={"parameters": {}},
                    headers=headers,
                ) as response:
                    assert response.status_code == 200
                    assert response.headers["content-type"] == CSV_TYPE
                    trace_id = response.headers[TRACE_HEADER]
                    for chunk in response.iter_bytes():
                        records += chunk.count(b"\n")
                        size += len(chunk)
                        tail = (tail + chunk)[-300:]
                status = client.get(
                    f"/api/v1/runs/{trace_id}", headers={"Cookie": headers["Cookie"]}
                )
            finally:
                done.set()
                thread.join()
                for _ in range(3):
                    samples.append(process.memory_info().rss)
                    sleep(0.5)
    # The header and exactly 200 000 data rows; row 200 001 was read, not sent.
    assert records == 200_001
    assert tail.endswith(b"\r\n200000," + b"x" * 280 + b"\r\n")
    assert status.status_code == 200, status.text
    outcome = status.json()
    assert (outcome["kind"], outcome["status"]) == ("export", "succeeded")
    assert outcome["completeness"] == "truncated"
    assert (outcome["row_count"], outcome["byte_count"]) == (200_000, size)
    assert max(samples) <= baseline + 100 * MIB

"""S12-TARGET-02: side effects that outlive a read-only target transaction.

Every run ends with ROLLBACK, so transaction-local effects vanish. Two kinds
survive it: session state of the pooled connection (session advisory locks,
dblink connections, prepared statements) and effects on other sessions
(`pg_terminate_backend` of a backend of the same role). Built-ins that run
SQL text (`query_to_xml`, `ts_stat`, ...) would reach every denied function
from inside a string literal, so they are denied themselves; a target-side
wrapper function stays possible (EXEC_PIPELINE.md §3.2), and the pool drops
its session state with `DISCARD ALL` before the connection is reused. The
connections of dblink and postgres_fdw are not part of it: DISCARD ALL leaves
them open (docs/SECURITY.md, residual of S12-TARGET-02).

S12-TARGET-04: psycopg notices a DISCARD only the first time it runs that
text, so target connections never prepare statements automatically.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
import test_preview_s4a as preview
import test_target_grants_s12 as grants
from fastapi.testclient import TestClient
from test_sqlcheck_s3a import _northwind_dsn

from sqlplus.sqlcheck import SQLRejected, validate_sql

db_url = preview.db_url
client = preview.client
target = grants.target

# Advisory keys of this file; below 2**32, so classid = 0 and objid = key.
LEAK_KEY = 5312002
WRAPPER_KEY = 5312003
WRAPPER = "public.sqlplus_s12_session_lock(bigint)"
DEADLINE_S = 10.0

SQL_RUNNING_CALLS = [
    "query_to_xml('SELECT 1', true, false, '')",
    "pg_catalog.query_to_xmlschema('SELECT 1', true, false, '')",
    "\"query_to_xml_and_xmlschema\"('SELECT 1', true, false, '')",
    "cursor_to_xml('c', 1, false, false, '')",
    "pg_catalog.cursor_to_xmlschema('c', false, false, '')",
    "ts_stat('SELECT to_tsvector(''a'')')",
    "PG_CATALOG.TS_REWRITE('a'::tsquery, 'SELECT ''a''::tsquery, ''b''::tsquery')",
]


@pytest.mark.parametrize("call", SQL_RUNNING_CALLS)
@pytest.mark.parametrize(
    "template",
    [
        "SELECT {call}",
        "SELECT CASE WHEN false THEN {call} END",
        "WITH q AS (SELECT {call} AS v) SELECT v FROM q",
        "SELECT * FROM LATERAL (SELECT {call}) AS q",
    ],
)
def test_builtins_that_run_sql_text_are_denied(call: str, template: str) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(template.format(call=call), {})
    assert caught.value.details.message_key == "function_not_allowed"


@pytest.mark.parametrize(
    "sql",
    [
        # The same leaf-name in another schema is a user function (§3.2).
        "SELECT reporting.query_to_xml('SELECT 1', true, false, '')",
        # Reads one relation the role can already SELECT; runs no SQL text.
        "SELECT table_to_xml('pg_catalog.pg_am'::regclass, true, false, '')",
        "SELECT to_tsvector('a') @@ 'a'::tsquery AS hit",
    ],
)
def test_false_reject_control(sql: str) -> None:
    validate_sql(sql, {})


# --- Through preview on PostgreSQL 16 ------------------------------------------------


def _admin() -> psycopg.Connection:
    return psycopg.connect(
        _northwind_dsn(os.environ.get("SQLPLUS_PGADMIN", "postgres")),
        autocommit=True,
    )


def _advisory_holders(key: int) -> list[str]:
    with _admin() as admin:
        rows = admin.execute(
            "SELECT a.application_name FROM pg_locks AS l"
            " JOIN pg_stat_activity AS a ON a.pid = l.pid"
            " WHERE l.locktype = 'advisory' AND l.granted"
            " AND l.classid = 0 AND l.objid = %s AND l.objsubid = 1",
            (key,),
        ).fetchall()
    return [str(row[0]) for row in rows]


def _preview(test_client: TestClient, headers: dict) -> tuple[int, list[dict] | dict]:
    version = test_client.get("/api/v1/reports/preview_report/draft").json()["version"]
    response = test_client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": version, "parameters": {}},
        headers=headers,
    )
    if response.status_code != 200:
        return response.status_code, response.json()
    return 200, [json.loads(line) for line in response.content.splitlines()]


def test_dynamic_sql_cannot_leave_a_session_lock_in_the_pool(
    db_url: str, client: TestClient
) -> None:
    assert _advisory_holders(LEAK_KEY) == []
    _draft, headers = preview._draft(
        db_url,
        client,
        f"SELECT query_to_xml('SELECT pg_advisory_lock({LEAK_KEY})',"
        " true, false, '')::text AS x",
    )
    status, body = _preview(client, headers)
    # The effect first: before S12 the run succeeded and the lock stayed.
    assert _advisory_holders(LEAK_KEY) == []
    assert status == 422, body
    assert body["error_class"] == "sql_rejected"
    assert body["details"]["message_key"] == "function_not_allowed"


def test_dynamic_sql_cannot_terminate_a_session_of_the_same_role(
    db_url: str, client: TestClient
) -> None:
    with psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True) as victim:
        [(pid,)] = victim.execute("SELECT pg_backend_pid()").fetchall()
        _draft, headers = preview._draft(
            db_url,
            client,
            f"SELECT query_to_xml('SELECT pg_terminate_backend({int(pid)})',"
            " true, false, '')::text AS x",
        )
        status, body = _preview(client, headers)
        # The effect first: before S12 the victim was gone at this point.
        assert victim.execute("SELECT 1").fetchall() == [(1,)]
        assert status == 422, body
        assert body["details"]["message_key"] == "function_not_allowed"


@pytest.fixture
def session_lock_wrapper() -> Iterator[None]:
    """A target-side wrapper the deny-list cannot see; removed afterwards."""
    with _admin() as admin:
        exists = admin.execute("SELECT to_regprocedure(%s)", (WRAPPER,)).fetchone()
        if exists is None or exists[0] is not None:
            pytest.fail(f"refusing to reuse existing {WRAPPER}")
        admin.execute(
            "CREATE FUNCTION public.sqlplus_s12_session_lock(key bigint)"
            " RETURNS boolean LANGUAGE plpgsql VOLATILE AS"
            " $$BEGIN PERFORM pg_advisory_lock(key); RETURN true; END$$"
        )
        try:
            admin.execute(f"REVOKE ALL ON FUNCTION {WRAPPER} FROM PUBLIC")
            admin.execute(f"GRANT EXECUTE ON FUNCTION {WRAPPER} TO northwind_ro")
            yield
        finally:
            admin.execute(f"DROP FUNCTION {WRAPPER}")


def test_pool_drops_session_state_before_reuse(
    db_url: str, client: TestClient, session_lock_wrapper: None
) -> None:
    assert _advisory_holders(WRAPPER_KEY) == []
    _draft, headers = preview._draft(
        db_url,
        client,
        f"SELECT public.sqlplus_s12_session_lock({WRAPPER_KEY}) AS held,"
        " pg_backend_pid() AS pid",
    )
    pids = set()
    # Seven runs: above the default prepare threshold of psycopg (5), which
    # target connections switch off (S12-TARGET-04).
    for _ in range(7):
        status, records = _preview(client, headers)
        assert status == 200, records
        assert [record["type"] for record in records] == ["header", "row", "trailer"]
        assert records[2]["error"] is None
        held, pid = records[1]["values"]
        assert held is True
        pids.add(pid)
        deadline = time.monotonic() + DEADLINE_S
        while _advisory_holders(WRAPPER_KEY):
            if time.monotonic() > deadline:
                pytest.fail("the pooled target connection kept a session lock")
            time.sleep(0.05)
    # One physical connection: the state was reset, not the connection closed.
    assert len(pids) == 1


def test_pooled_connection_serves_leases_outside_a_transaction(
    target: dict[str, Any],
) -> None:
    # A run ends with rollback(), which also clears the prepared-statement
    # cache of psycopg; a lease without a transaction does not.
    leases = 12
    seen: list[tuple[int, int | None, int]] = []

    async def steps(registry: Any, row: dict[str, object], _lease_pid: Any) -> None:
        async def load_row() -> dict[str, object]:
            return row

        for _ in range(leases):
            async with registry.lease(int(row["id"]), load_row, timeout_s=5.0) as conn:
                cursor = await conn.execute(
                    "SELECT pg_backend_pid(), count(*) FROM pg_prepared_statements"
                )
                found = await cursor.fetchone()
                assert found is not None
                seen.append((int(found[0]), conn.prepare_threshold, int(found[1])))
        assert registry.connect_counter.attempts == 1

    grants._registry_run(target, steps)
    assert len(seen) == leases
    assert {pid for pid, _threshold, _prepared in seen} == {seen[0][0]}
    assert {threshold for _pid, threshold, _prepared in seen} == {None}
    assert {prepared for _pid, _threshold, prepared in seen} == {0}

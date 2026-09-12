import json
import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from validator import validate_sql

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT / "corpus.json").read_text(encoding="utf-8"))
ACCEPTED = [case for case in CORPUS if case["expected"] == "accept"]


def _case_id(case: dict[str, object]) -> str:
    return str(case["id"])


def _dsn(user: str) -> str:
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    database = os.environ.get("SQLPLUS_PGDATABASE", "northwind")
    return f"host={host} port={port} dbname={database} user={user}"


@pytest.fixture(scope="module", autouse=True)
def safe_reporting_function() -> Iterator[None]:
    """Provide the §3.2 false-positive function, then restore the database."""
    admin_user = os.environ.get("SQLPLUS_PGADMIN", "postgres")
    schema_created = False
    function_created = False
    granted_schema = False
    granted_function = False
    signature = "reporting.pg_notify(text,text)"

    with psycopg.connect(_dsn(admin_user), autocommit=True) as admin:
        schema_exists = admin.execute(
            "SELECT to_regnamespace('reporting') IS NOT NULL"
        ).fetchone()[0]
        if not schema_exists:
            admin.execute("CREATE SCHEMA reporting")
            schema_created = True

        function_exists = admin.execute(
            "SELECT to_regprocedure(%s) IS NOT NULL", (signature,)
        ).fetchone()[0]
        if not function_exists:
            admin.execute(
                "CREATE FUNCTION reporting.pg_notify(text, text) "
                "RETURNS text LANGUAGE sql IMMUTABLE "
                "RETURN $1 || ':' || $2"
            )
            function_created = True

        had_schema_usage = admin.execute(
            "SELECT has_schema_privilege('northwind_ro', 'reporting', 'USAGE')"
        ).fetchone()[0]
        if not had_schema_usage:
            admin.execute("GRANT USAGE ON SCHEMA reporting TO northwind_ro")
            granted_schema = True

        had_function_execute = admin.execute(
            "SELECT has_function_privilege('northwind_ro', %s, 'EXECUTE')",
            (signature,),
        ).fetchone()[0]
        if not had_function_execute:
            admin.execute(
                "GRANT EXECUTE ON FUNCTION reporting.pg_notify(text, text) "
                "TO northwind_ro"
            )
            granted_function = True

        try:
            yield
        finally:
            if granted_function and not function_created:
                admin.execute(
                    "REVOKE EXECUTE ON FUNCTION reporting.pg_notify(text, text) "
                    "FROM northwind_ro"
                )
            if function_created:
                admin.execute("DROP FUNCTION reporting.pg_notify(text, text)")
            if granted_schema and not schema_created:
                admin.execute("REVOKE USAGE ON SCHEMA reporting FROM northwind_ro")
            if schema_created:
                admin.execute("DROP SCHEMA reporting")


@pytest.fixture(scope="module")
def read_only_connection() -> Iterator[psycopg.Connection]:
    with psycopg.connect(_dsn("northwind_ro"), autocommit=True) as connection:
        yield connection


@pytest.mark.parametrize("case", ACCEPTED, ids=_case_id)
def test_every_accepted_case_explains_as_northwind_ro(
    read_only_connection: psycopg.Connection,
    case: dict[str, object],
) -> None:
    result = validate_sql(str(case["sql"]), dict(case["metadata"]))
    query = (
        "EXPLAIN (FORMAT JSON) SELECT * FROM (\n"
        f"{result.bind_sql}\n"
        ") AS sqlplus_q "
        "LIMIT CAST(%(__sqlplus_limit)s AS integer)"
    )
    params = dict(case["values"])
    params["__sqlplus_limit"] = 0
    with read_only_connection.transaction():
        read_only_connection.execute("SET TRANSACTION READ ONLY")
        cursor = read_only_connection.execute(query, params)
        protocol_sql = cursor._query.query.decode("utf-8")
        plan = cursor.fetchone()
    assert plan is not None
    author_start = protocol_sql.index("\n") + 1
    author_end = protocol_sql.rindex("\n) AS sqlplus_q")
    assert protocol_sql[author_start:author_end] == result.parse_sql


@pytest.mark.parametrize(
    "case",
    [case for case in ACCEPTED if "driver_expected" in case],
    ids=_case_id,
)
def test_observable_scalar_controls_preserve_driver_values_and_percent(
    read_only_connection: psycopg.Connection,
    case: dict[str, object],
) -> None:
    result = validate_sql(str(case["sql"]), dict(case["metadata"]))
    query = (
        "SELECT * FROM (\n"
        f"{result.bind_sql}\n"
        ") AS sqlplus_q "
        "LIMIT CAST(%(__sqlplus_limit)s AS integer)"
    )
    params = dict(case["values"])
    params["__sqlplus_limit"] = 1
    with read_only_connection.transaction():
        read_only_connection.execute("SET TRANSACTION READ ONLY")
        row = read_only_connection.execute(query, params).fetchone()
    assert row is not None
    assert row[0] == case["driver_expected"]

"""S12 adversarial combinations beyond the S3a lexical regression corpus."""

from __future__ import annotations

import os
import unicodedata

import psycopg
import pytest
from pgutil import require_postgres, target_host_port
from sqlplus.execution.parameters import (
    InvalidParameter,
    ParameterSpec,
    prepare_parameters,
)
from sqlplus.execution.sorting import RevisionColumn, normalize_sort
from sqlplus.sqlcheck import SQLRejected, validate_sql


@pytest.mark.parametrize(
    "call",
    [
        r"""U&"pg_\006eotify"('s12', 'payload')""",
        r"""U&"pg!005fcatalog" UESCAPE '!' . "set_config"('search_path','public',false)""",
        '"pg_catalog" /* separator */ . "lo_import"(\'/tmp/s12\')',
        "public.\"dblink_exec\"('host=invalid', 'SELECT 1')",
    ],
)
@pytest.mark.parametrize(
    "template",
    [
        "SELECT {call}",
        "SELECT CASE WHEN false THEN {call} ELSE NULL END",
        "WITH q AS (SELECT {call} AS v) SELECT v FROM q",
        "SELECT * FROM LATERAL (SELECT {call}) AS q",
    ],
)
def test_encoded_dangerous_calls_are_rejected_at_every_depth(
    call: str, template: str
) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(template.format(call=call), {})
    assert caught.value.details.message_key == "function_not_allowed"
    assert "payload" not in str(caught.value)


@pytest.mark.parametrize(
    "query",
    [
        "WITH outer_q AS (WITH d AS (DELETE FROM victim RETURNING *) SELECT * FROM d) SELECT * FROM outer_q",
        "SELECT * FROM (WITH d AS (UPDATE victim SET n=1 RETURNING *) SELECT * FROM d) AS q",
        "WITH d AS (INSERT INTO victim VALUES (1) RETURNING *) SELECT 1 UNION ALL SELECT 2",
        "SELECT * FROM (SELECT * FROM victim FOR KEY SHARE) AS q",
        "WITH q AS (SELECT * FROM victim FOR NO KEY UPDATE NOWAIT) SELECT * FROM q",
        "SELECT 1 INTO TEMPORARY s12_sink",
        "SELECT ';' AS v; /* nested /* comment */ */ DELETE FROM victim",
        "SELECT $$; DROP TABLE victim;$$; SELECT 2",
    ],
)
def test_structural_bypasses_fail_closed(query: str) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(query, {})
    # A syntax error must not masquerade as proof of structural admission.
    assert caught.value.details.message_key in {
        "data_modification_not_allowed",
        "row_locking_not_allowed",
        "select_into_not_allowed",
        "multiple_statements_not_allowed",
    }


@pytest.mark.parametrize(
    "field,payload",
    [
        ("column", 'value"; SELECT pg_sleep(10); --'),
        ("column", "value\u200b"),
        ("direction", "asc NULLS FIRST; SELECT 1"),
        ("direction", "asc\n"),
        ("nulls", "first; SELECT 1"),
        ("nulls", "first\x00"),
    ],
)
def test_sort_injection_is_rejected_without_echo(field: str, payload: str) -> None:
    item = {"column": "value", "direction": "asc", "nulls": "last", field: payload}
    with pytest.raises(InvalidParameter) as caught:
        normalize_sort([item], [RevisionColumn("value", True, False)], [])
    assert caught.value.details.as_dict() == {"name": "sort"}
    assert payload not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        "'; SELECT pg_sleep(10); --",
        "'); DROP TABLE victim; /*",
        "$tag$; SELECT pg_notify('s12','payload'); $tag$",
        "%(other)s :hidden \\ ' \" 100%",
        "e\u0301\u202e'; SELECT 1; --",
    ],
)
def test_injected_bind_round_trips_as_one_value_on_postgres(payload: str) -> None:
    require_postgres()
    host, port = target_host_port()
    statement = validate_sql(
        "SELECT :value AS v, ':hidden; SELECT 2' AS literal", {"value": "text"}
    )
    prepared = prepare_parameters(
        {"value": payload}, [ParameterSpec("value", "text", "text")]
    )
    assert statement.ordered_names == ("value",)
    with psycopg.connect(
        host=host,
        port=port,
        dbname=os.environ.get("SQLPLUS_PGDATABASE", "northwind"),
        user="northwind_ro",
        autocommit=True,
    ) as conn:
        conn.execute("BEGIN READ ONLY")
        try:
            conn.execute("SET LOCAL statement_timeout = '1000ms'")
            rows = conn.execute(statement.bind_sql, prepared.bound).fetchall()
            assert rows == [
                (unicodedata.normalize("NFC", payload), ":hidden; SELECT 2")
            ]
        finally:
            conn.execute("ROLLBACK")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT $$; SELECT pg_notify('x','y'); :hidden$$ AS value",
        "SELECT '/* DELETE FROM victim */ ;' AS value",
        "SELECT 1 /* pg_notify('x','y') /* ; */ :hidden */ AS value",
    ],
)
def test_sql_like_literals_and_comments_are_not_false_positives(query: str) -> None:
    assert validate_sql(query, {}).ordered_names == ()

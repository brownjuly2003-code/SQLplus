from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from pglast import parse_sql
from pglast.parser import ParseError

from pgutil import require_postgres
from sqlplus.sqlcheck import SQLRejected, tokenize_sql, validate_sql


CORPUS_PATH = Path(__file__).with_name("sql_validation_corpus_s3a.json")
CORPUS = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
ACCEPTED = [case for case in CORPUS if case["expected"] == "accept"]


def _case_id(case: dict[str, object]) -> str:
    return str(case["id"])


def _northwind_dsn(user: str) -> str:
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    database = os.environ.get("SQLPLUS_PGDATABASE", "northwind")
    return f"host={host} port={port} dbname={database} user={user}"


def _schema_snapshot(
    connection: psycopg.Connection[tuple[object, ...]],
) -> tuple[str, str | None] | None:
    row = connection.execute(
        "SELECT pg_get_userbyid(nspowner), nspacl::text "
        "FROM pg_namespace WHERE nspname = 'reporting'"
    ).fetchone()
    if row is None:
        return None
    return str(row[0]), None if row[1] is None else str(row[1])


def _function_snapshot(
    connection: psycopg.Connection[tuple[object, ...]],
    signature: str,
) -> tuple[str, str | None] | None:
    row = connection.execute(
        "SELECT pg_get_userbyid(p.proowner), p.proacl::text "
        "FROM pg_proc AS p WHERE p.oid = to_regprocedure(%s)",
        (signature,),
    ).fetchone()
    if row is None:
        return None
    return str(row[0]), None if row[1] is None else str(row[1])


def _privilege_snapshot(
    connection: psycopg.Connection[tuple[object, ...]],
    signature: str,
) -> tuple[bool, bool]:
    schema_exists = connection.execute(
        "SELECT to_regnamespace('reporting') IS NOT NULL"
    ).fetchone()
    has_schema_usage = bool(schema_exists and schema_exists[0]) and bool(
        connection.execute(
            "SELECT has_schema_privilege('northwind_ro', 'reporting', 'USAGE')"
        ).fetchone()[0]
    )
    function_execute = connection.execute(
        "SELECT has_function_privilege('northwind_ro', p.oid, 'EXECUTE') "
        "FROM pg_proc AS p WHERE p.oid = to_regprocedure(%s)",
        (signature,),
    ).fetchone()
    has_function_execute = bool(function_execute and function_execute[0])
    return has_schema_usage, has_function_execute


@pytest.fixture(scope="module")
def safe_reporting_function() -> Iterator[None]:
    require_postgres()
    signature = "reporting.pg_notify(text,text)"
    admin_user = os.environ.get("SQLPLUS_PGADMIN", "postgres")
    schema_created = False
    function_created = False
    schema_granted = False
    function_granted = False
    with psycopg.connect(_northwind_dsn(admin_user), autocommit=True) as admin:
        schema_before = _schema_snapshot(admin)
        function_before = _function_snapshot(admin, signature)
        privileges_before = _privilege_snapshot(admin, signature)
        if function_before is not None:
            pytest.fail(
                "refusing to reuse existing reporting.pg_notify(text,text); "
                "drop it or run on a clean database"
            )
        try:
            if schema_before is None:
                admin.execute("CREATE SCHEMA reporting")
                schema_created = True
            admin.execute(
                "CREATE FUNCTION reporting.pg_notify(text, text) "
                "RETURNS void LANGUAGE sql IMMUTABLE RETURN NULL"
            )
            admin.execute(
                "REVOKE ALL ON FUNCTION reporting.pg_notify(text, text) FROM PUBLIC"
            )
            function_created = True
            if not _privilege_snapshot(admin, signature)[0]:
                admin.execute("GRANT USAGE ON SCHEMA reporting TO northwind_ro")
                schema_granted = True
            if not _privilege_snapshot(admin, signature)[1]:
                admin.execute(
                    "GRANT EXECUTE ON FUNCTION reporting.pg_notify(text, text) "
                    "TO northwind_ro"
                )
                function_granted = True
            yield
        finally:
            if function_granted and not function_created:
                admin.execute(
                    "REVOKE EXECUTE ON FUNCTION reporting.pg_notify(text, text) "
                    "FROM northwind_ro"
                )
            if function_created:
                admin.execute("DROP FUNCTION reporting.pg_notify(text, text)")
            if schema_granted and not schema_created:
                admin.execute("REVOKE USAGE ON SCHEMA reporting FROM northwind_ro")
            if schema_created:
                admin.execute("DROP SCHEMA reporting")
            assert _schema_snapshot(admin) == schema_before
            assert _function_snapshot(admin, signature) == function_before
            assert _privilege_snapshot(admin, signature) == privileges_before


@pytest.fixture(scope="module")
def read_only_connection() -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    require_postgres()
    with psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True) as connection:
        yield connection


@contextmanager
def _read_only_transaction(
    connection: psycopg.Connection[tuple[object, ...]],
) -> Iterator[None]:
    connection.execute("BEGIN READ ONLY")
    try:
        yield
    finally:
        connection.execute("ROLLBACK")


def _wrapped_query(sql: str, *, explain: bool) -> str:
    prefix = "EXPLAIN (FORMAT JSON) " if explain else ""
    return (
        f"{prefix}SELECT * FROM (\n{sql}\n) AS sqlplus_q "
        "LIMIT CAST(%(__sqlplus_limit)s AS integer)"
    )


def _sent_subquery(protocol_sql: str) -> str:
    return protocol_sql.split("FROM (\n", 1)[1].rsplit("\n) AS sqlplus_q", 1)[0]


def test_copied_corpus_has_all_s1b2_cases() -> None:
    assert len(CORPUS) == 121
    assert sum(case["expected"] == "accept" for case in CORPUS) == 60
    assert sum(case["expected"] == "reject" for case in CORPUS) == 61
    assert len({case["id"] for case in CORPUS}) == 121


@pytest.mark.parametrize("case", CORPUS, ids=_case_id)
def test_s1b2_corpus_table_drives_library(case: dict[str, object]) -> None:
    if case["expected"] == "accept":
        result = validate_sql(str(case["sql"]), dict(case["metadata"]))
        assert list(result.ordered_names) == case["expected_params"]
        assert result.bind_sql
        assert result.parse_sql
        return

    with pytest.raises(SQLRejected) as caught:
        validate_sql(str(case["sql"]), dict(case["metadata"]))
    expected_error = case["error"]
    assert caught.value.error_class == expected_error["class"]
    assert caught.value.details.message_key == expected_error["message"]
    actual_byte = (
        None
        if caught.value.details.position is None
        else caught.value.details.position.byte
    )
    assert actual_byte == expected_error["byte"]


def test_library_result_renders_casts_and_maps_author_bytes() -> None:
    sql = "SELECT café=:id, :id, '100%' AS note; -- trailing %\n"
    result = validate_sql(sql, {"id": "integer"})
    assert result.ordered_names == ("id",)
    assert [occurrence.ordinal for occurrence in result.occurrences] == [1, 1]
    assert result.bind_sql.count("CAST(%(id)s AS integer)") == 2
    assert result.parse_sql.count("CAST($1 AS integer)") == 2
    source_colons = [occurrence.source_start for occurrence in result.occurrences]
    for rendered_sql, position_map, cast in (
        (result.bind_sql, result.bind_position_map, "CAST(%(id)s AS integer)"),
        (result.parse_sql, result.parse_position_map, "CAST($1 AS integer)"),
    ):
        start = len(rendered_sql[: rendered_sql.index(cast)].encode("utf-8"))
        end = start + len(cast.encode("utf-8"))
        assert {position_map.source_offset(offset) for offset in range(start, end)} == {
            source_colons[0]
        }
    bind_percent = result.bind_sql.encode("utf-8").index(b"%%")
    source_percent = sql.encode("utf-8").index(b"%")
    assert result.bind_position_map.source_offset(bind_percent) == source_percent
    assert result.bind_position_map.source_offset(bind_percent + 1) == source_percent
    assert result.bind_position_map.removed_source_ranges == (
        (sql.encode("utf-8").index(b";"), len(sql.encode("utf-8"))),
    )


def test_sec_s3a_01_library_rejects_dml_ctes() -> None:
    statements = (
        "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
        "WITH i AS (INSERT INTO orders DEFAULT VALUES RETURNING *) SELECT * FROM i",
        "WITH u AS (UPDATE orders SET ship_name = ship_name RETURNING *) SELECT * FROM u",
    )
    for sql in statements:
        with pytest.raises(SQLRejected) as caught:
            validate_sql(sql, {})
        assert caught.value.details.message_key == "data_modification_not_allowed"
        assert caught.value.details.position is None


def test_sec_s3a_02_library_rejects_multi_into_and_locks() -> None:
    expectations = {
        "SELECT 1; SELECT 2": "multiple_statements_not_allowed",
        "SELECT 1 INTO scratch_table": "select_into_not_allowed",
        "SELECT * FROM orders FOR UPDATE": "row_locking_not_allowed",
    }
    for sql, message_key in expectations.items():
        with pytest.raises(SQLRejected) as caught:
            validate_sql(sql, {})
        assert caught.value.details.message_key == message_key


def test_sec_s3a_03_safe_fixture_and_denylist(
    safe_reporting_function: None,
    read_only_connection: psycopg.Connection[tuple[object, ...]],
) -> None:
    accepted = validate_sql("SELECT reporting.pg_notify('channel', 'payload')", {})
    with _read_only_transaction(read_only_connection):
        plan = read_only_connection.execute(
            _wrapped_query(accepted.bind_sql, explain=True),
            {"__sqlplus_limit": 0},
        ).fetchone()
    assert plan is not None
    for sql in (
        "SELECT pg_notify('channel', 'payload')",
        "SELECT pg_catalog.set_config('x', 'y', false)",
    ):
        with pytest.raises(SQLRejected) as caught:
            validate_sql(sql, {})
        assert caught.value.details.message_key == "function_not_allowed"


@pytest.mark.parametrize(
    "sql",
    (
        "SELECT northwind.pg_catalog.pg_notify('x', 'y')",
        "SELECT northwind.pg_catalog.set_config('a', 'b', false)",
        "SELECT northwind.pg_catalog.pg_advisory_lock(1)",
        "SELECT northwind.public.dblink_exec('x')",
    ),
)
def test_three_part_catalog_and_dblink_calls_are_denied(sql: str) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, {})
    assert caught.value.details.message_key == "function_not_allowed"
    assert caught.value.details.as_dict()["position"] == {
        "byte": len("SELECT ".encode("utf-8")),
        "line": 1,
        "column": 8,
    }


def test_three_part_reporting_control_is_accepted() -> None:
    result = validate_sql("SELECT northwind.reporting.pg_notify('x', 'y')", {})
    assert result.ordered_names == ()


@pytest.mark.parametrize("case", ACCEPTED, ids=_case_id)
def test_every_accepted_case_explains_as_northwind_ro(
    safe_reporting_function: None,
    read_only_connection: psycopg.Connection[tuple[object, ...]],
    case: dict[str, object],
) -> None:
    result = validate_sql(str(case["sql"]), dict(case["metadata"]))
    parameters = dict(case["values"])
    parameters["__sqlplus_limit"] = 0
    with _read_only_transaction(read_only_connection):
        cursor = read_only_connection.execute(
            _wrapped_query(result.bind_sql, explain=True), parameters
        )
        protocol_sql = cursor._query.query.decode("utf-8")
        plan = cursor.fetchone()
    assert plan is not None
    assert _sent_subquery(protocol_sql) == result.parse_sql


def test_sec_s3a_04_only_real_bind_reaches_psycopg(
    read_only_connection: psycopg.Connection[tuple[object, ...]],
) -> None:
    sql = (
        "SELECT E'a'\n'\\' :hidden' AS continued, ':quoted_marker' AS quoted, "
        ":real AS actual "
        "/* :comment_marker */ , $tag$:dollar_marker$tag$ AS dollar_value"
    )
    injected_value = "x'); DELETE FROM orders; -- parameter_marker"
    result = validate_sql(sql, {"real": "text"})
    with _read_only_transaction(read_only_connection):
        cursor = read_only_connection.execute(
            _wrapped_query(result.bind_sql, explain=False),
            {"real": injected_value, "__sqlplus_limit": 1},
        )
        protocol_sql = cursor._query.query.decode("utf-8")
        row = cursor.fetchone()
    sent_subquery = _sent_subquery(protocol_sql)
    assert result.ordered_names == ("real",)
    assert row is not None
    assert row[2] == injected_value
    assert row[0] == "a' :hidden"
    assert "':quoted_marker'" in sent_subquery
    assert "/* :comment_marker */" in sent_subquery
    assert "$tag$:dollar_marker$tag$" in sent_subquery
    assert parse_sql(sent_subquery) == parse_sql(result.parse_sql)


def test_string_continuations_preserve_escape_mode_and_real_bind() -> None:
    escaped = "SELECT E'a'\n'\\' :hidden'"
    standard = "SELECT 'a'\n'b'"
    for sql, expected_value in (
        (escaped, "a' :hidden"),
        (standard, "ab"),
    ):
        result = validate_sql(sql, {})
        assert result.ordered_names == ()
        statement = parse_sql(result.parse_sql)[0].stmt
        assert statement.targetList[0].val.val.sval == expected_value


@pytest.mark.parametrize(
    ("sql", "expected_position"),
    (
        ("SELECT 'a' -- c\n'b' AS v", {"byte": 11, "line": 1, "column": 12}),
        (
            "SELECT E'a' -- c\n'\\' :hidden' AS v",
            {"byte": 12, "line": 1, "column": 13},
        ),
        (
            "SELECT 'a'\n  -- c\n'b' AS v",
            {"byte": 13, "line": 2, "column": 3},
        ),
    ),
)
def test_comment_in_string_continuation_fails_closed(
    sql: str, expected_position: dict[str, int]
) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, {})
    assert caught.value.details.as_dict() == {
        "message_key": "string_continuation_comment_not_supported",
        "position": expected_position,
    }


def test_string_continuation_comment_controls_and_identifier_comments() -> None:
    assert validate_sql("SELECT 'a' -- c\nAS v", {}).ordered_names == ()

    identifiers = validate_sql('SELECT "a" -- c\n"b" FROM (SELECT 1 AS a) AS t', {})
    statement = parse_sql(identifiers.parse_sql)[0].stmt
    assert statement.targetList[0].val.fields[0].sval == "a"
    assert statement.targetList[0].name == "b"


def test_line_comment_ends_at_carriage_return_and_real_bind_reaches_server(
    read_only_connection: psycopg.Connection[tuple[object, ...]],
) -> None:
    result = validate_sql("SELECT 1 -- c\r, :p", {"p": "integer"})
    assert result.ordered_names == ("p",)
    assert len(parse_sql(result.parse_sql)[0].stmt.targetList) == 2
    with _read_only_transaction(read_only_connection):
        row = read_only_connection.execute(
            _wrapped_query(result.bind_sql, explain=False),
            {"p": 2, "__sqlplus_limit": 1},
        ).fetchone()
    assert row == (1, 2)


def test_postgres_whitespace_and_non_ascii_identifiers_follow_target_scanner() -> None:
    trailing_alias = "SELECT 1 \u00a0"
    named_alias = "SELECT 1 AS \u00a0x"
    for sql, expected_alias in ((trailing_alias, "\u00a0"), (named_alias, "\u00a0x")):
        result = validate_sql(sql, {})
        assert result.parse_sql == sql
        statement = parse_sql(result.parse_sql)[0].stmt
        assert statement.targetList[0].name == expected_alias

    with pytest.raises(SQLRejected) as terminal_non_ascii:
        validate_sql("SELECT 1;\u00a0", {})
    assert (
        terminal_non_ascii.value.details.message_key
        == "multiple_statements_not_allowed"
    )

    vertical_tab = "SELECT 1\vAS x"
    with pytest.raises(SQLRejected) as rejected_vertical_tab:
        validate_sql(vertical_tab, {})
    assert rejected_vertical_tab.value.details.as_dict() == {
        "message_key": "parse_error",
        "position": {"byte": 8, "line": 1, "column": 9},
    }

    for sql in ("SELECT '\v' AS x", "SELECT 1 /* \v */ AS x", "SELECT 1\fAS x"):
        assert validate_sql(sql, {}).parse_sql == sql


def test_metadata_rejections_include_only_the_contract_parameter_name() -> None:
    with pytest.raises(SQLRejected) as missing:
        validate_sql("SELECT :missing", {})
    assert missing.value.details.as_dict() == {
        "message_key": "parameter_metadata_missing",
        "position": {"byte": 7, "line": 1, "column": 8},
        "parameter_name": "missing",
    }

    with pytest.raises(SQLRejected) as unused:
        validate_sql("SELECT 1", {"unused": "integer"})
    assert unused.value.details.as_dict() == {
        "message_key": "parameter_metadata_unused",
        "position": None,
        "parameter_name": "unused",
    }

    with pytest.raises(SQLRejected) as first_missing:
        validate_sql("SELECT :second, :first", {})
    assert first_missing.value.details.as_dict()["parameter_name"] == "second"

    with pytest.raises(SQLRejected) as first_unused:
        validate_sql("SELECT 1", {"z": "integer", "a": "integer"})
    assert first_unused.value.details.as_dict()["parameter_name"] == "a"

    with pytest.raises(SQLRejected) as denied:
        validate_sql("SELECT pg_notify('channel', 'payload')", {})
    assert "parameter_name" not in denied.value.details.as_dict()


def test_safe_reporting_fixture_refuses_existing_function_without_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture_globals = safe_reporting_function.__wrapped__.__globals__
    calls: list[str] = []

    class FakeConnection:
        def __enter__(self) -> FakeConnection:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, *_args: object, **_kwargs: object) -> None:
            calls.append("execute")
            raise AssertionError("fixture must not issue a statement")

    def fake_connect(*_args: object, **_kwargs: object) -> FakeConnection:
        return FakeConnection()

    monkeypatch.setitem(fixture_globals, "require_postgres", lambda: None)
    monkeypatch.setitem(
        fixture_globals, "_schema_snapshot", lambda _connection: ("postgres", None)
    )
    monkeypatch.setitem(
        fixture_globals,
        "_function_snapshot",
        lambda _connection, _signature: ("postgres", None),
    )
    monkeypatch.setitem(
        fixture_globals,
        "_privilege_snapshot",
        lambda _connection, _signature: (True, False),
    )
    monkeypatch.setattr(psycopg, "connect", fake_connect)

    with pytest.raises(pytest.fail.Exception, match=r"reporting\.pg_notify"):
        next(safe_reporting_function.__wrapped__())
    assert calls == []


def test_rejection_details_are_safe_and_character_columns_are_unicode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sql_marker = "literal_marker_never_logged"
    parameter_marker = "parameter_marker_never_logged"
    parameter_values = {"value": parameter_marker}
    sql = f"SELECT Я😀, pg_notify('{sql_marker}', :value)"
    caplog.set_level("DEBUG")
    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, {"value": "text"})
    error = caught.value
    assert error.details.as_dict() == {
        "message_key": "function_not_allowed",
        "position": {
            "byte": len(sql[: sql.index("pg_notify")].encode("utf-8")),
            "line": 1,
            "column": sql.index("pg_notify") + 1,
        },
    }
    assert sql_marker not in str(error)
    assert sql_marker not in repr(error)
    assert parameter_values["value"] not in str(error)
    assert parameter_values["value"] not in repr(error)
    assert all(
        sql_marker not in record.getMessage()
        and parameter_values["value"] not in record.getMessage()
        for record in caplog.records
    )


def test_eof_parse_error_has_null_position() -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql("SELECT (", {})
    assert caught.value.details.as_dict() == {
        "message_key": "parse_error",
        "position": None,
    }


def test_parameter_and_native_placeholder_digits_are_ascii_only() -> None:
    tokenized = tokenize_sql("SELECT :p١", {"p": "integer"})
    assert tokenized.ordered_names == ("p",)
    with pytest.raises(SQLRejected) as caught:
        validate_sql("SELECT $١", {})
    assert caught.value.details.message_key == "parse_error"


def test_pglast_8_4_parse_error_double_converts_multibyte_position() -> None:
    with pytest.raises(ParseError) as caught:
        parse_sql("SELECT 'Я😀' FROM FROM")
    assert caught.value.args[1] == 13


@pytest.mark.parametrize(
    ("sql", "parameter_types", "expected_position"),
    (
        ("SELECT 'Я😀' FROM FROM", {}, {"byte": 21, "line": 1, "column": 18}),
        ("SELECT 'Я', 1 2", {}, {"byte": 15, "line": 1, "column": 15}),
        ('SELECT "Сумма",, 1', {}, {"byte": 20, "line": 1, "column": 16}),
        (
            'SELECT 1 AS "Я"\nFROM FROM',
            {},
            {"byte": 22, "line": 2, "column": 6},
        ),
        (
            "SELECT 'ЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯЯ', (,)",
            {},
            {"byte": 52, "line": 1, "column": 33},
        ),
        (
            "SELECT 'Я😀', :p FROM FROM",
            {"p": "integer"},
            {"byte": 25, "line": 1, "column": 22},
        ),
        (
            "SELECT 'ЯЯЯЯЯ', 1))",
            {},
            {"byte": 22, "line": 1, "column": 18},
        ),
        (
            "SELECT 'ЯЯЯЯЯЯЯ', (1))",
            {},
            {"byte": 28, "line": 1, "column": 22},
        ),
        (
            "SELECT 'ЯЯЯЯ' LIMIT 1, 2",
            {},
            {"byte": 18, "line": 1, "column": 15},
        ),
        ("SELECT '€€€' FROM FROM", {}, {"byte": 24, "line": 1, "column": 19}),
        ("SELECT '中文字' FROM FROM", {}, {"byte": 24, "line": 1, "column": 19}),
        ("SELECT 'Я', 123abc", {}, {"byte": 13, "line": 1, "column": 13}),
        ("SELECT 1 FROM FROM", {}, {"byte": 14, "line": 1, "column": 15}),
        ("SELECT 'Итого' || (", {}, None),
    ),
)
def test_parse_error_positions_after_multibyte_author_text(
    sql: str,
    parameter_types: dict[str, str],
    expected_position: dict[str, int] | None,
) -> None:
    with pytest.raises(SQLRejected) as caught:
        validate_sql(sql, parameter_types)
    assert caught.value.details.message_key == "parse_error"
    assert caught.value.details.as_dict()["position"] == expected_position

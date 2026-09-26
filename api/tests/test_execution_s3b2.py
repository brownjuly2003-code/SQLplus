from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from uuid import UUID

import psycopg
import pytest
from pgutil import require_postgres
from psycopg.pq import TransactionStatus

from sqlplus.execution import (
    EffectiveBudget,
    RunSortItem,
    adapt_parameters,
    resolve_budget,
)
from sqlplus.execution.target import (
    BUILTIN_TYPES,
    DescriptorColumn,
    OutputColumn,
    TargetExecutionError,
    build_data_wrapper,
    build_descriptor_wrapper,
    canonical_descriptor,
    compare_schema_fingerprint,
    describe_query,
    open_data_cursor,
    target_error,
    target_transaction,
)
from sqlplus.jcs import sha256_hex
from sqlplus.sqlcheck import validate_sql


def _northwind_dsn(user: str) -> str:
    host = os.environ.get("SQLPLUS_PGHOST", "localhost")
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    database = os.environ.get("SQLPLUS_PGDATABASE", "northwind")
    return f"host={host} port={port} dbname={database} user={user}"


@pytest.fixture(scope="module")
def northwind_ro() -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    require_postgres()
    with psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True) as conn:
        yield conn


def _schema_snapshot(
    conn: psycopg.Connection[tuple[object, ...]],
) -> tuple[str, str | None] | None:
    row = conn.execute(
        "SELECT pg_get_userbyid(nspowner), nspacl::text "
        "FROM pg_namespace WHERE nspname = 's3b2_exec_fixture'"
    ).fetchone()
    if row is None:
        return None
    return str(row[0]), None if row[1] is None else str(row[1])


@pytest.fixture(scope="module")
def side_effect_fixture() -> Iterator[dict[str, int]]:
    """Fixture follows the S3a snapshot/restore rule and never grants PUBLIC."""
    require_postgres()
    admin_user = os.environ.get("SQLPLUS_PGADMIN", "postgres")
    with psycopg.connect(_northwind_dsn(admin_user), autocommit=True) as admin:
        before = _schema_snapshot(admin)
        if before is not None:
            pytest.fail("refusing to reuse existing s3b2_exec_fixture schema")
        try:
            admin.execute("CREATE SCHEMA s3b2_exec_fixture")
            admin.execute(
                "CREATE TABLE s3b2_exec_fixture.side_effects (id integer NOT NULL)"
            )
            admin.execute("CREATE DOMAIN s3b2_exec_fixture.s3b2_domain AS text")
            admin.execute(
                "CREATE TYPE s3b2_exec_fixture.s3b2_enum AS ENUM ('one', 'two')"
            )
            admin.execute(
                "CREATE TYPE s3b2_exec_fixture.s3b2_composite AS (value integer)"
            )
            admin.execute(
                "CREATE FUNCTION s3b2_exec_fixture.s3b2_side_effect() "
                "RETURNS integer LANGUAGE plpgsql SECURITY DEFINER "
                "SET search_path = s3b2_exec_fixture "
                "AS $$ BEGIN INSERT INTO side_effects VALUES (1); RETURN 1; END $$"
            )
            admin.execute("REVOKE ALL ON SCHEMA s3b2_exec_fixture FROM PUBLIC")
            admin.execute(
                "REVOKE ALL ON FUNCTION s3b2_exec_fixture.s3b2_side_effect() FROM PUBLIC"
            )
            admin.execute(
                "REVOKE ALL ON FUNCTION s3b2_exec_fixture.s3b2_side_effect() "
                "FROM northwind_ro"
            )
            for type_name in ("s3b2_domain", "s3b2_enum", "s3b2_composite"):
                admin.execute(
                    f"REVOKE ALL ON TYPE s3b2_exec_fixture.{type_name} FROM PUBLIC"
                )
                admin.execute(
                    f"GRANT USAGE ON TYPE s3b2_exec_fixture.{type_name} TO northwind_ro"
                )
            admin.execute("GRANT USAGE ON SCHEMA s3b2_exec_fixture TO northwind_ro")
            type_oids = {
                name: int(
                    admin.execute(
                        "SELECT %s::regtype::oid",
                        (f"s3b2_exec_fixture.{name}",),
                    ).fetchone()[0]
                )
                for name in ("s3b2_domain", "s3b2_enum", "s3b2_composite")
            }
            yield type_oids
        finally:
            admin.execute("DROP SCHEMA IF EXISTS s3b2_exec_fixture CASCADE")
            assert _schema_snapshot(admin) == before


def _budget(cell_cap: int = 64) -> EffectiveBudget:
    return resolve_budget("view", connection_budget={"cell_cap": cell_cap})


def _describe(conn: psycopg.Connection[tuple[object, ...]], sql_text: str):
    tokenized = validate_sql(sql_text, {})
    return describe_query(conn, tokenized.bind_sql, {})


def test_descriptor_uses_validated_bind_sql_typed_binds_and_limit_zero(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    tokenized = validate_sql(
        "SELECT :id AS id, 'label'::text AS label", {"id": "integer"}
    )
    binds = adapt_parameters(
        {"id": 7}, [{"name": "id", "pg_type": "integer", "ui_type": "number"}]
    )
    wrapper = build_descriptor_wrapper(tokenized.bind_sql, binds)
    rendered = wrapper.query.as_string(northwind_ro)
    assert rendered == (
        "SELECT q.* FROM (SELECT CAST(%(id)s AS integer) AS id, 'label'::text AS label) "
        "AS q LIMIT %(__sqlplus_descriptor_limit)s"
    )
    assert wrapper.bindings == {"id": 7, "__sqlplus_descriptor_limit": 0}
    descriptor = describe_query(northwind_ro, tokenized.bind_sql, binds)
    assert [(column.name, column.pg_type) for column in descriptor.columns] == [
        ("id", "integer"),
        ("label", "text"),
    ]
    data = build_data_wrapper(
        tokenized.bind_sql,
        descriptor,
        (OutputColumn("id", True, "none"), OutputColumn("label", True, "none")),
        (),
        _budget(),
        bound_values=binds,
    )
    assert data.bindings == {
        "id": 7,
        "__sqlplus_limit": _budget().query_limit,
        "__sqlplus_offset": 0,
        "__sqlplus_cell_chars": 65,
    }
    assert northwind_ro.execute(data.query, data.bindings).fetchone() == (7, "label")


def test_supported_catalog_oids_and_arrays_are_fixed_on_postgres_16(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    expected = {
        oid: (type_name, array_oid)
        for oid, (type_name, array_oid) in BUILTIN_TYPES.items()
    }
    rows = northwind_ro.execute(
        "SELECT oid, typname, typarray FROM pg_type WHERE oid = ANY(%s) ORDER BY oid",
        (list(expected),),
    ).fetchall()
    assert len(rows) == len(expected)
    for oid, typname, array_oid in rows:
        assert int(oid) in expected
        assert int(array_oid) == expected[int(oid)][1]
        assert (
            str(typname)
            == {
                16: "bool",
                17: "bytea",
                20: "int8",
                21: "int2",
                23: "int4",
                25: "text",
                114: "json",
                700: "float4",
                701: "float8",
                1043: "varchar",
                1082: "date",
                1114: "timestamp",
                1184: "timestamptz",
                1700: "numeric",
                2950: "uuid",
                3802: "jsonb",
            }[int(oid)]
        )


def test_supported_literals_arrays_null_and_fixed_width_stay_canonical(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    scalars = (
        "true::boolean AS boolean, decode('0102', 'hex') AS bytea, 1::bigint AS bigint, "
        "1::smallint AS smallint, 1::integer AS integer, 'text'::text AS text, "
        "'{\"a\":1}'::json AS json, 1::real AS real, 1::double precision AS double_precision, "
        "'v'::varchar(3) AS varchar, DATE '2026-01-01' AS date, "
        "TIMESTAMP '2026-01-01 01:02:03' AS timestamp, "
        "TIMESTAMPTZ '2026-01-01 01:02:03+00' AS timestamptz, 1.25::numeric(10,2) AS numeric, "
        "'00000000-0000-0000-0000-000000000001'::uuid AS uuid, '{\"a\":1}'::jsonb AS jsonb"
    )
    arrays = ", ".join(
        f"ARRAY[{expression}] AS {name}_array"
        for name, expression in (
            ("boolean", "true::boolean"),
            ("bytea", "decode('01', 'hex')"),
            ("bigint", "1::bigint"),
            ("smallint", "1::smallint"),
            ("integer", "1::integer"),
            ("text", "'x'::text"),
            ("json", "'{\"a\":1}'::json"),
            ("real", "1::real"),
            ("double_precision", "1::double precision"),
            ("varchar", "'x'::varchar"),
            ("date", "DATE '2026-01-01'"),
            ("timestamp", "TIMESTAMP '2026-01-01 00:00:00'"),
            ("timestamptz", "TIMESTAMPTZ '2026-01-01 00:00:00+00'"),
            ("numeric", "1::numeric"),
            ("uuid", "'00000000-0000-0000-0000-000000000001'::uuid"),
            ("jsonb", "'{\"a\":1}'::jsonb"),
        )
    )
    source = (
        f"SELECT {scalars}, {arrays}, ARRAY[[1, 2], [3, 4]]::integer[] AS multidimensional, "
        "ARRAY[]::integer[] AS empty_array, NULL::integer[] AS null_array"
    )
    descriptor = _describe(northwind_ro, source)
    expected_scalars = [item[0] for item in BUILTIN_TYPES.values()]
    assert [column.pg_type for column in descriptor.columns[:16]] == expected_scalars
    assert [column.pg_type for column in descriptor.columns[16:32]] == [
        f"{type_name}[]" for type_name in expected_scalars
    ]
    assert [column.pg_type for column in descriptor.columns[32:]] == [
        "integer[]",
        "integer[]",
        "integer[]",
    ]
    metadata = [
        OutputColumn(column.name, True, "none") for column in descriptor.columns
    ]
    wrapper = build_data_wrapper(source, descriptor, metadata, [], _budget())
    row = northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone()
    assert row is not None
    assert type(row[4]) is int


@pytest.mark.parametrize(
    "sql_text",
    (
        "SELECT ROW(1, 2) AS record",
        "SELECT int4range(1, 2) AS range",
        "SELECT int4multirange(int4range(1, 2)) AS multirange",
        "SELECT 'x'::name AS name",
        "SELECT 'x'::bpchar AS bpchar",
        "SELECT 1::oid AS oid",
        "SELECT interval '1 hour' AS interval",
        "SELECT time '12:00:00' AS time",
        "SELECT timetz '12:00:00+00' AS timetz",
        "SELECT 1::money AS money",
    ),
)
def test_unsupported_builtin_families_fail_driver_before_header(
    northwind_ro: psycopg.Connection[tuple[object, ...]], sql_text: str
) -> None:
    with pytest.raises(TargetExecutionError) as caught:
        _describe(northwind_ro, sql_text)
    assert caught.value.error_class == "driver"
    assert caught.value.message_key == "run.unsupported_output_type"


def test_user_types_and_unknown_extension_oid_fail_before_header(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
    side_effect_fixture: dict[str, int],
) -> None:
    for sql_text in (
        "SELECT 'one'::s3b2_exec_fixture.s3b2_enum AS enum",
        "SELECT ROW(1)::s3b2_exec_fixture.s3b2_composite AS composite",
        "SELECT ARRAY['one'::s3b2_exec_fixture.s3b2_enum] AS unsupported_array",
    ):
        with pytest.raises(TargetExecutionError) as caught:
            _describe(northwind_ro, sql_text)
        assert (caught.value.error_class, caught.value.message_key) == (
            "driver",
            "run.unsupported_output_type",
        )
    with pytest.raises(TargetExecutionError) as caught:
        canonical_descriptor((DescriptorColumn("extension", 999_999, -1),))
    assert (caught.value.error_class, caught.value.message_key) == (
        "driver",
        "run.unsupported_output_type",
    )


def test_domain_output_uses_base_type_only_when_supported(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = "SELECT 'x'::information_schema.character_data AS value"
    descriptor = _describe(northwind_ro, source)
    assert [(column.name, column.pg_type) for column in descriptor.columns] == [
        ("value", "varchar")
    ]
    wrapper = build_data_wrapper(
        source, descriptor, (OutputColumn("value", True, "none"),), (), _budget()
    )
    assert northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone() == ("x",)

    for unsupported_source in (
        "SELECT 'x'::information_schema.sql_identifier AS value",
        "SELECT ARRAY['x'::information_schema.character_data] AS value",
    ):
        with pytest.raises(TargetExecutionError) as caught:
            _describe(northwind_ro, unsupported_source)
        assert (caught.value.error_class, caught.value.message_key) == (
            "driver",
            "run.unsupported_output_type",
        )


def test_descriptor_fingerprint_is_nfc_stable_and_detects_name_order_type_drift() -> (
    None
):
    base = canonical_descriptor(
        (DescriptorColumn("cafe\u0301", 25, -1), DescriptorColumn("id", 23, -1))
    )
    same = canonical_descriptor(
        (DescriptorColumn("café", 25, 999), DescriptorColumn("id", 23, -1))
    )
    assert base.fingerprint == same.fingerprint
    assert base.fingerprint == sha256_hex(
        {
            "columns": [
                {"name": "café", "pg_type": "text"},
                {"name": "id", "pg_type": "integer"},
            ]
        }
    )
    assert (
        base.fingerprint
        != canonical_descriptor(
            (DescriptorColumn("other", 25, -1), DescriptorColumn("id", 23, -1))
        ).fingerprint
    )
    assert (
        base.fingerprint
        != canonical_descriptor(
            (DescriptorColumn("id", 23, -1), DescriptorColumn("café", 25, -1))
        ).fingerprint
    )
    assert (
        base.fingerprint
        != canonical_descriptor(
            (DescriptorColumn("café", 23, -1), DescriptorColumn("id", 23, -1))
        ).fingerprint
    )
    matched = compare_schema_fingerprint(base, same.fingerprint)
    drift = compare_schema_fingerprint(base, "0" * 64)
    assert (matched.matches, matched.error_class) == (True, None)
    assert (drift.matches, drift.error_class, drift.fingerprint) == (
        False,
        "schema_drift",
        base.fingerprint,
    )


def test_variable_width_projection_is_server_bounded_and_bytea_has_no_newline(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = (
        "SELECT repeat('text-', 30) AS text_value, "
        "json_build_object('value', repeat('json-', 30)) AS json_value, "
        "jsonb_build_object('value', repeat('jsonb-', 30)) AS jsonb_value, "
        "decode(repeat('ab', 80), 'hex') AS bytea_value, "
        "array_fill('array-value'::text, ARRAY[30]) AS array_value"
    )
    descriptor = _describe(northwind_ro, source)
    wrapper = build_data_wrapper(
        source,
        descriptor,
        [OutputColumn(column.name, True, "none") for column in descriptor.columns],
        [],
        _budget(10),
    )
    row = northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone()
    assert row is not None
    assert all(type(value) is str and len(value) <= 11 for value in row)
    assert "\n" not in row[3]
    rendered = wrapper.query.as_string(northwind_ro)
    assert "replace(encode" in rendered
    assert "to_json" in rendered


@pytest.mark.parametrize("kind", ("view", "preview", "drill", "export"))
@pytest.mark.parametrize("can_view_pii", (False, True))
def test_sec_s3b06_wrapper_masks_secret_and_unauthorized_pii_for_every_kind(
    northwind_ro: psycopg.Connection[tuple[object, ...]], kind: str, can_view_pii: bool
) -> None:
    source = (
        "SELECT 's3b2-none-sentinel'::text AS none_value, "
        "'s3b2-pii-sentinel'::text AS pii_value, "
        "'s3b2-secret-sentinel'::text AS secret_value, "
        "'s3b2-hidden-sentinel'::text AS hidden_value"
    )
    descriptor = _describe(northwind_ro, source)
    wrapper = build_data_wrapper(
        source,
        descriptor,
        (
            OutputColumn("none_value", True, "none"),
            OutputColumn("pii_value", True, "pii"),
            OutputColumn("secret_value", True, "secret"),
            OutputColumn("hidden_value", False, "none"),
        ),
        [],
        resolve_budget(kind),
        can_view_pii=can_view_pii,
    )
    row = northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone()
    assert row is not None
    assert row[0] == "s3b2-none-sentinel"
    assert row[1] == ("s3b2-pii-sentinel" if can_view_pii else None)
    assert row[2] is None
    assert [(column.pg_type, column.masked) for column in wrapper.columns] == [
        ("text", False),
        ("text", not can_view_pii),
        ("text", True),
    ]
    assert "s3b2-secret-sentinel" not in repr(row)
    if not can_view_pii:
        assert "s3b2-pii-sentinel" not in repr(row)


def test_false_reject_sql_like_quoted_and_cyrillic_identifiers_use_identifier(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = (
        'SELECT 1::integer AS "select", 2::integer AS "a""b", 3::integer AS "Сумма"'
    )
    descriptor = _describe(northwind_ro, source)
    wrapper = build_data_wrapper(
        source,
        descriptor,
        [OutputColumn(column.name, True, "none") for column in descriptor.columns],
        (
            RunSortItem("select", "asc", "last"),
            RunSortItem('a"b', "desc", "first"),
            RunSortItem("Сумма", "asc", "last"),
        ),
        _budget(),
    )
    assert northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone() == (1, 2, 3)
    rendered = wrapper.query.as_string(northwind_ro)
    assert 'q."select" ASC NULLS LAST' in rendered
    assert 'q."a""b" DESC NULLS FIRST' in rendered
    assert 'q."Сумма" ASC NULLS LAST' in rendered


def test_nfd_source_identifier_uses_raw_sql_name_and_nfc_contract(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = r'SELECT 1::integer AS U&"caf\0065\0301"'
    descriptor = _describe(northwind_ro, source)
    assert [(column.name, column.pg_type) for column in descriptor.columns] == [
        ("café", "integer")
    ]
    wrapper = build_data_wrapper(
        source,
        descriptor,
        (OutputColumn("café", True, "none"),),
        (RunSortItem("café", "asc", "last"),),
        _budget(),
    )
    assert wrapper.columns[0].name == "café"
    assert northwind_ro.execute(wrapper.query, wrapper.bindings).fetchone() == (1,)


def test_data_wrapper_rejects_nfc_duplicate_source_names(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = r'SELECT 1::integer AS U&"caf\0065\0301", 2::integer AS "café"'
    descriptor = _describe(northwind_ro, source)
    assert [column.name for column in descriptor.columns] == ["café", "café"]
    with pytest.raises(ValueError, match="invalid wrapper columns"):
        build_data_wrapper(
            source,
            descriptor,
            (OutputColumn("café", True, "none"),),
            (),
            _budget(),
        )


def test_sec_s3b02_transaction_is_read_only_and_overrides_session_string_mode(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    northwind_ro.execute("SET standard_conforming_strings = off")
    budget = _budget()
    trace_id = UUID("12345678-1234-5678-1234-567812345678")
    with target_transaction(northwind_ro, budget, trace_id):
        settings = northwind_ro.execute(
            "SELECT current_setting('transaction_read_only'), "
            "current_setting('TimeZone'), current_setting('standard_conforming_strings'), "
            "(SELECT setting FROM pg_settings WHERE name = 'statement_timeout'), "
            "(SELECT setting FROM pg_settings WHERE name = 'lock_timeout'), "
            "(SELECT setting FROM pg_settings WHERE name = 'idle_in_transaction_session_timeout')"
        ).fetchone()
        assert settings == (
            "on",
            "UTC",
            "on",
            str(budget.timeout_ms),
            str(budget.lock_timeout),
            str(budget.idle_in_transaction_session_timeout),
        )
        assert northwind_ro.execute("SELECT 'literal\\backslash'").fetchone() == (
            "literal\\backslash",
        )
        assert northwind_ro.execute("SELECT 1").fetchone() == (1,)
        with pytest.raises(psycopg.Error) as caught:
            northwind_ro.execute(
                "CREATE TABLE public.s3b2_read_only_probe (id integer)"
            )
        assert caught.value.sqlstate == "25006"
    assert northwind_ro.execute(
        "SELECT to_regclass('public.s3b2_read_only_probe')"
    ).fetchone() == (None,)


def test_named_cursor_uses_only_trace_hex(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    source = "SELECT 1::integer AS id"
    descriptor = _describe(northwind_ro, source)
    wrapper = build_data_wrapper(
        source, descriptor, (OutputColumn("id", True, "none"),), [], _budget()
    )
    trace_id = UUID("12345678-1234-5678-1234-567812345678")
    with target_transaction(northwind_ro, _budget(), trace_id):
        cursor = open_data_cursor(northwind_ro, trace_id, wrapper)
        try:
            assert cursor.name == "sqlplus_12345678123456781234567812345678"
            assert cursor.fetchone() == (1,)
        finally:
            cursor.close()


def test_validated_select_permission_failure_and_connection_loss_are_safe_typed_errors(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
    side_effect_fixture: dict[str, int],
) -> None:
    source = "SELECT s3b2_exec_fixture.s3b2_side_effect() AS result"
    with target_transaction(
        northwind_ro, _budget(), UUID("12345678-1234-5678-1234-567812345678")
    ):
        with pytest.raises(TargetExecutionError) as caught:
            _describe(northwind_ro, source)
        assert (caught.value.error_class, caught.value.sqlstate) == ("driver", "42501")
        assert "permission denied" not in str(caught.value)
    admin_user = os.environ.get("SQLPLUS_PGADMIN", "postgres")
    with psycopg.connect(_northwind_dsn(admin_user), autocommit=True) as admin:
        assert admin.execute(
            "SELECT count(*) FROM s3b2_exec_fixture.side_effects"
        ).fetchone() == (0,)
    error = target_error(psycopg.OperationalError("raw target failure"))
    assert (error.error_class, error.message_key) == (
        "connection",
        "run.connection_unavailable",
    )
    assert "raw target failure" not in str(error)


@pytest.mark.parametrize(
    ("driver_error", "error_class", "message_key", "sqlstate"),
    (
        (psycopg.errors.QueryCanceled(), "timeout", "run.timeout", "57014"),
        (psycopg.errors.LockNotAvailable(), "driver", "run.driver_error", "55P03"),
        (
            psycopg.errors.AdminShutdown(),
            "connection",
            "run.connection_unavailable",
            "57P01",
        ),
        (psycopg.errors.InsufficientPrivilege(), "driver", "run.driver_error", "42501"),
        (psycopg.OperationalError(), "connection", "run.connection_unavailable", None),
    ),
)
def test_target_error_classifies_sqlstate_before_exception_family(
    driver_error: psycopg.Error,
    error_class: str,
    message_key: str,
    sqlstate: str | None,
) -> None:
    mapped = target_error(driver_error)
    assert (mapped.error_class, mapped.message_key, mapped.sqlstate) == (
        error_class,
        message_key,
        sqlstate,
    )


def test_statement_timeout_is_typed_and_connection_remains_usable(
    northwind_ro: psycopg.Connection[tuple[object, ...]],
) -> None:
    budget = replace(_budget(), timeout_ms=10)
    with target_transaction(
        northwind_ro, budget, UUID("12345678-1234-5678-1234-567812345678")
    ):
        with pytest.raises(psycopg.errors.QueryCanceled) as caught:
            northwind_ro.execute("SELECT pg_sleep(0.1)")
        mapped = target_error(caught.value)
    assert (mapped.error_class, mapped.message_key, mapped.sqlstate) == (
        "timeout",
        "run.timeout",
        "57014",
    )
    assert northwind_ro.execute("SELECT 1").fetchone() == (1,)


@pytest.mark.parametrize("entrypoint", ("transaction", "descriptor", "data_cursor"))
def test_closed_connection_is_classified_at_each_target_entrypoint(
    entrypoint: str,
) -> None:
    connection = psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True)
    connection.close()
    source = "SELECT 1::integer AS value"
    trace_id = UUID("12345678-1234-5678-1234-567812345678")
    with pytest.raises(TargetExecutionError) as caught:
        if entrypoint == "transaction":
            with target_transaction(connection, _budget(), trace_id):
                pass
        elif entrypoint == "descriptor":
            _describe(connection, source)
        else:
            descriptor = canonical_descriptor((DescriptorColumn("value", 23, -1),))
            wrapper = build_data_wrapper(
                source,
                descriptor,
                (OutputColumn("value", True, "none"),),
                (),
                _budget(),
            )
            open_data_cursor(connection, trace_id, wrapper)
    assert (caught.value.error_class, caught.value.message_key) == (
        "connection",
        "run.connection_unavailable",
    )


def test_target_transaction_rejects_caller_transaction_without_rollback() -> None:
    with psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True) as connection:
        connection.execute("BEGIN")
        connection.execute("SET LOCAL application_name = 's3b2_keep'")
        with (
            pytest.raises(psycopg.ProgrammingError),
            target_transaction(
                connection, _budget(), UUID("12345678-1234-5678-1234-567812345678")
            ),
        ):
            pass
        assert connection.info.transaction_status == TransactionStatus.INTRANS
        assert connection.execute("SHOW application_name").fetchone() == ("s3b2_keep",)
        connection.rollback()


def test_target_transaction_requires_autocommit_before_begin() -> None:
    with psycopg.connect(
        _northwind_dsn("northwind_ro"), autocommit=False
    ) as connection:
        with (
            pytest.raises(psycopg.ProgrammingError),
            target_transaction(
                connection, _budget(), UUID("12345678-1234-5678-1234-567812345678")
            ),
        ):
            pass
        assert connection.info.transaction_status == TransactionStatus.IDLE


@pytest.mark.parametrize("body_raises", (False, True))
def test_broken_backend_cleanup_preserves_classified_connection_error(
    body_raises: bool,
) -> None:
    admin_user = os.environ.get("SQLPLUS_PGADMIN", "postgres")
    with psycopg.connect(_northwind_dsn("northwind_ro"), autocommit=True) as connection:
        with (
            pytest.raises(TargetExecutionError) as caught,
            target_transaction(
                connection, _budget(), UUID("12345678-1234-5678-1234-567812345678")
            ),
        ):
            with psycopg.connect(_northwind_dsn(admin_user), autocommit=True) as admin:
                assert admin.execute(
                    "SELECT pg_terminate_backend(%s, %s)",
                    (connection.info.backend_pid, 5000),
                ).fetchone() == (True,)
            if body_raises:
                try:
                    connection.execute("SELECT 1")
                except psycopg.Error as error:
                    raise target_error(error, connection) from None
        assert (caught.value.error_class, caught.value.message_key) == (
            "connection",
            "run.connection_unavailable",
        )

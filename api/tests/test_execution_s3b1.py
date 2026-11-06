"""S3b1 execution input, canonicalization, budget, sort, and run-row contracts."""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import psycopg
import pytest
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb

from sqlplus.execution import (
    AssistUnavailable,
    InvalidParameter,
    InvalidRequest,
    ParameterSpec,
    RevisionColumn,
    RunCreate,
    RunSortItem,
    SortContractItem,
    TerminalOutcome,
    adapt_parameters,
    create_run,
    finish_run,
    normalize_sort,
    prepare_parameters,
    reap_runs,
    resolve_budget,
)
from sqlplus.execution.budget import CONNECTION_BUDGET_CEILINGS, PROFILE_DEFAULTS
from sqlplus.jcs import JCSRejected, canonicalize, sha256_hex
from sqlplus.execution.runs import _REAPER_SQL


def _spec(name: str, pg_type: str, **kwargs: object) -> ParameterSpec:
    ui_type = {
        "text": "text",
        "smallint": "number",
        "integer": "number",
        "bigint": "number",
        "numeric": "number",
        "boolean": "boolean",
        "date": "date",
        "timestamptz": "datetime",
        "uuid": "text",
    }[pg_type]
    return ParameterSpec(name, pg_type, ui_type, **kwargs)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5e-324, "5e-324"),
        (-5e-324, "-5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e+308"),
        (-1.7976931348623157e308, "-1.7976931348623157e+308"),
        (9007199254740992, "9007199254740992"),
        (-9007199254740992, "-9007199254740992"),
        (295147905179352830000.0, "295147905179352830000"),
        (2.9514790517935287e-308, "2.951479051793529e-308"),
        (1e23, "1e+23"),
        (1.0000000000000001e23, "1.0000000000000001e+23"),
        (1.0000000000000003e23, "1.0000000000000003e+23"),
        (999999999999999900000.0, "999999999999999900000"),
        (1e21, "1e+21"),
        (1.0000000000000001e21, "1.0000000000000001e+21"),
        (9.999999999999997e22, "9.999999999999997e+22"),
        (333333333.3333332, "333333333.3333332"),
        (333333333.33333325, "333333333.33333325"),
        (333333333.33333329, "333333333.3333333"),
        (1e30, "1e+30"),
        (4.50, "4.5"),
        (2e-3, "0.002"),
        (1e-27, "1e-27"),
        (1e20, "100000000000000000000"),
        (1e-6, "0.000001"),
        (1e-7, "1e-7"),
    ],
)
def test_jcs_rfc8785_number_vectors(value: float | int, expected: str) -> None:
    assert canonicalize(value) == expected


def test_jcs_full_json_model_sorting_escaping_and_schema_hash() -> None:
    value = {"\ue000": 2, "\U0001f600": 1, "s": '\b\t\n\f\r\x00"\\/\u2028'}
    assert canonicalize(value) == (
        '{"s":"\\b\\t\\n\\f\\r\\u0000\\"\\\\/\u2028","😀":1,"\ue000":2}'
    )
    schema = {"columns": [{"name": "café", "pg_type": "text"}]}
    assert sha256_hex(schema) == (
        "54918b6cace34c26268c7fdc784c5a9e17a99ad341d62c68a40910b1dcdbee98"
    )


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), -float("inf"), 2**53 + 1]
)
def test_jcs_rejects_unrepresentable_numbers(value: object) -> None:
    with pytest.raises(JCSRejected):
        canonicalize(value)


def test_jcs_rejects_lone_surrogate() -> None:
    with pytest.raises(JCSRejected):
        canonicalize("bad\ud800")


@pytest.mark.parametrize(
    ("pg_type", "wire_value", "expected_type"),
    [
        ("text", "café", str),
        ("smallint", -32768, int),
        ("integer", 2_147_483_647, int),
        ("bigint", "-9223372036854775808", int),
        ("numeric", "123.4500", Decimal),
        ("boolean", False, bool),
        ("date", "2026-02-28", object),
        ("timestamptz", "2026-02-28T12:34:56+05:30", object),
        ("uuid", "123e4567-e89b-12d3-a456-426614174000", UUID),
    ],
)
def test_parameter_adapter_accepts_every_type_edge(
    pg_type: str, wire_value: object, expected_type: type[object]
) -> None:
    name = "p"
    bound = adapt_parameters({name: wire_value}, [_spec(name, pg_type)])
    assert isinstance(bound[name], expected_type)
    if pg_type == "numeric":
        assert bound[name] == Decimal("123.4500")
    if pg_type == "timestamptz":
        assert bound[name].utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    ("pg_type", "wire_value"),
    [
        ("smallint", -32769),
        ("smallint", True),
        ("integer", 2_147_483_648),
        ("bigint", "01"),
        ("bigint", "9223372036854775808"),
        ("bigint", 1),
        ("numeric", "1e3"),
        ("numeric", "+1"),
        ("numeric", " 1"),
        ("numeric", "1_000"),
        ("numeric", "1" * 257),
        ("numeric", 1.0),
        ("boolean", 0),
        ("date", "2026-02-30"),
        ("timestamptz", "2026-02-28T12:34:56"),
        ("uuid", "123E4567-E89B-12D3-A456-426614174000"),
    ],
)
def test_parameter_adapter_rejects_wrong_strict_wire_form(
    pg_type: str, wire_value: object
) -> None:
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters({"p": wire_value}, [_spec("p", pg_type)])
    assert caught.value.error_class == "invalid_parameter"
    assert caught.value.details.name == "p"
    assert str(caught.value) != str(wire_value)


def test_parameter_adapter_controls_default_optional_null_and_allowed_values() -> None:
    specs = [
        _spec("defaulted", "integer", required=True, default_value=7),
        _spec("optional", "text", required=False),
        _spec("amount", "numeric", allowed_values=("1.0",)),
        _spec("instant", "timestamptz", allowed_values=("2026-01-01T00:00:00Z",)),
        _spec(
            "identifier",
            "uuid",
            allowed_values=("123e4567-e89b-12d3-a456-426614174000",),
        ),
        _spec("label", "text", allowed_values=("café",)),
    ]
    bound = adapt_parameters(
        {
            "optional": None,
            "amount": "1.00",
            "instant": "2025-12-31T19:00:00-05:00",
            "identifier": "123e4567-e89b-12d3-a456-426614174000",
            "label": "cafe\u0301",
        },
        specs,
    )
    assert bound["defaulted"] == 7
    assert bound["optional"] is None
    assert bound["amount"] == Decimal("1.00")
    assert bound["label"] == "café"


def test_parameter_adapter_accepts_exact_value_boundaries() -> None:
    assert adapt_parameters({"p": 32767}, [_spec("p", "smallint")])["p"] == 32767
    assert adapt_parameters({"p": -(2**31)}, [_spec("p", "integer")])["p"] == -(2**31)
    assert (
        adapt_parameters({"p": "9223372036854775807"}, [_spec("p", "bigint")])["p"]
        == 2**63 - 1
    )
    assert adapt_parameters({"p": "9" * 256}, [_spec("p", "numeric")])["p"] == Decimal(
        "9" * 256
    )
    text = "x" * (64 * 1024)
    assert adapt_parameters({"p": text}, [_spec("p", "text")])["p"] == text
    with pytest.raises(InvalidParameter):
        adapt_parameters({"p": text + "x"}, [_spec("p", "text")])


def test_parameter_adapter_rejects_non_array_allowed_values() -> None:
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters(
            {"p": "x"},
            [
                {
                    "name": "p",
                    "pg_type": "text",
                    "ui_type": "text",
                    "allowed_values": "x",
                }
            ],
        )
    assert caught.value.details.name == "p"


def test_parameter_specs_normalize_allowed_values_and_enforce_sealed_bounds() -> None:
    accepted = adapt_parameters(
        {"p": "café"},
        [_spec("p", "text", allowed_values=("cafe\u0301",))],
    )
    assert accepted["p"] == "café"
    invalid_specs = (
        _spec("not-valid-name", "text"),
        _spec("p", "text", allowed_values="x"),  # type: ignore[arg-type]
        _spec("p", "text", allowed_values=tuple("x" for _ in range(1001))),
        _spec("p", "text", allowed_values=tuple("x" * (64 * 1024) for _ in range(4))),
    )
    for spec in invalid_specs:
        with pytest.raises(InvalidParameter) as caught:
            adapt_parameters({"p": "x"}, [spec])
        assert caught.value.error_class == "invalid_parameter"


def test_parameter_adapter_accepts_legal_name_and_object_size_boundaries() -> None:
    max_name = "_" + "a" * 127
    assert adapt_parameters({max_name: "x"}, [_spec(max_name, "text")])[max_name] == "x"
    hundred_specs = [_spec(f"p{index}", "integer") for index in range(100)]
    hundred_values = {spec.name: 1 for spec in hundred_specs}
    assert adapt_parameters(hundred_values, hundred_specs) == hundred_values
    large_specs = [_spec(f"p{index}", "text") for index in range(4)]
    large_values = {spec.name: "x" * 65_500 for spec in large_specs}
    assert prepare_parameters(large_values, large_specs).bound == large_values


def test_parameter_adapter_refusal_order_and_bounds() -> None:
    specs = [_spec("required", "integer", required=True), _spec("z", "text")]
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters({"unknown": 1, "required": None}, specs)
    assert caught.value.details.name == "unknown"
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters({}, specs)
    assert caught.value.details.name == "required"
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters({"required": None}, specs)
    assert caught.value.details.name == "required"
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"z": {"nested": 1}, "required": []}, specs)
    assert caught.value.details.name == "required"
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters([], specs)
    assert caught.value.details.name is None
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"z": "x" * (256 * 1024)}, specs)
    assert caught.value.details.name is None
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"z": "bad\ud800"}, specs)
    assert caught.value.details.name == "z"


def test_parameter_adapter_rejects_reserved_and_more_than_one_hundred() -> None:
    with pytest.raises(InvalidParameter):
        adapt_parameters({"__sqlplus_limit": 1}, [_spec("__sqlplus_limit", "integer")])
    specs = [_spec(f"p{index}", "integer") for index in range(101)]
    values = {spec.name: 1 for spec in specs}
    with pytest.raises(InvalidParameter):
        adapt_parameters(values, specs)


def test_params_hash_is_nfc_stable_order_independent_defaulted_and_sensitive() -> None:
    specs = [_spec("label", "text"), _spec("count", "bigint", default_value="7")]
    first = prepare_parameters({"label": "cafe\u0301"}, specs)
    second = prepare_parameters({"label": "café"}, specs)
    changed = prepare_parameters({"label": "other"}, specs)
    assert first.params_hash == second.params_hash
    assert first.normalized == {"label": "café", "count": "7"}
    assert first.params_hash != changed.params_hash
    assert (
        first.params_hash
        == hashlib.sha256(canonicalize(first.normalized).encode("utf-8")).hexdigest()
    )


def test_params_hash_is_computed_before_later_type_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[object] = []
    original = sha256_hex

    def record_hash(value: object) -> str:
        observed.append(value)
        return original(value)

    monkeypatch.setattr("sqlplus.execution.parameters.sha256_hex", record_hash)
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"p": "not-a-bigint"}, [_spec("p", "bigint")])
    assert caught.value.details.name == "p"
    assert observed == [{"p": "not-a-bigint"}]
    observed.clear()
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"unknown": 7}, [_spec("p", "integer")])
    assert caught.value.details.name == "unknown"
    assert observed == [{"unknown": 7}]


@pytest.mark.parametrize("kind", ["view", "preview", "drill", "export"])
def test_budget_profile_defaults_and_audit_limits(kind: str) -> None:
    budget = resolve_budget(
        kind,
        connection_max_concurrency=3,
        max_concurrent_runs=2,
    )
    stored = budget.as_dict()
    assert stored["connection_max_concurrency"] == 3
    assert stored["max_concurrent_runs"] == 2
    assert stored["query_limit"] == stored["result_cap"] + 1
    if kind == "export":
        assert "page_size" not in stored
        assert stored["result_cap"] == stored["row_cap"]
    else:
        assert stored["remaining_row_cap"] == stored["row_cap"]


def test_budget_strict_layers_runtime_and_page_clamp() -> None:
    budget = resolve_budget(
        "view",
        connection_budget={"row_cap": 80, "lock_timeout": 500},
        revision_budget={"row_cap": 50, "timeout_ms": 1_000},
        runtime={"page_size": 900, "timeout_ms": 500},
        offset=45,
    )
    assert budget.row_cap == 50
    assert budget.timeout_ms == 500
    assert budget.page_size == 5
    assert budget.remaining_row_cap == 5
    assert budget.result_cap == 5
    assert budget.query_limit == 6


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"connection_budget": {"row_cap": 200_001}},
        {"connection_budget": {"page_size": 1}},
        {"revision_budget": {"byte_cap": 8_388_609}},
        {"revision_budget": {"row_cap": 501}},
        {"revision_budget": {"lock_timeout": 1}},
        {"runtime": {"timeout_ms": 5_001}},
        {"runtime": {"row_cap": 1}},
        {"runtime": {"page_size": 0}},
        {"offset": -1},
        {"offset": 500},
        {"offset": 2_147_483_648},
    ],
)
def test_budget_rejects_raise_unknown_nonpositive_and_bad_offset(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(InvalidRequest) as caught:
        resolve_budget("view", **kwargs)
    assert caught.value.error_class == "invalid_request"


def test_a_layer_above_the_profile_of_the_kind_leaves_the_profile_value() -> None:
    """A connection value valid up to the export ceilings and a draft value
    valid up to the view profile never turn a run into HTTP 400: each kind
    takes the stricter of its profile and the layer (AUTHORING §11, ADMIN §3.7).
    """
    connection = {"row_cap": 1_000, "byte_cap": 4 * 1024 * 1024, "timeout_ms": 60_000}
    draft = {"row_cap": 300, "byte_cap": 4 * 1024 * 1024}
    for kind in ("view", "drill"):
        budget = resolve_budget(
            kind, connection_budget=connection, revision_budget=draft
        )
        assert (budget.row_cap, budget.byte_cap, budget.timeout_ms) == (
            300,
            4 * 1024 * 1024,
            5_000,
        )
    preview = resolve_budget(
        "preview", connection_budget=connection, revision_budget=draft
    )
    assert (preview.row_cap, preview.byte_cap, preview.page_size) == (
        200,
        2 * 1024 * 1024,
        200,
    )
    export = resolve_budget(
        "export", connection_budget=connection, revision_budget={"row_cap": 150_000}
    )
    assert (export.row_cap, export.byte_cap, export.timeout_ms) == (
        1_000,
        4 * 1024 * 1024,
        60_000,
    )


@pytest.mark.parametrize("kind", ["view", "preview", "drill", "export"])
def test_connection_ceilings_are_the_largest_profile_values(kind: str) -> None:
    stored = resolve_budget(
        kind, connection_budget=CONNECTION_BUDGET_CEILINGS
    ).as_dict()
    for key, value in PROFILE_DEFAULTS[kind].items():
        if key != "page_size":
            assert stored[key] == value, key
    assert CONNECTION_BUDGET_CEILINGS == {
        key: value
        for key, value in PROFILE_DEFAULTS["export"].items()
        if key != "page_size"
    }


def test_a_report_budget_is_capped_by_the_profile_of_its_field() -> None:
    """`budget` serves view, drill and preview, `export_budget` the export."""
    for kind in ("view", "drill", "preview"):
        with pytest.raises(InvalidRequest):
            resolve_budget(kind, revision_budget={"row_cap": 501})
    assert resolve_budget("export", revision_budget={"row_cap": 200_000}).row_cap == (
        200_000
    )
    with pytest.raises(InvalidRequest):
        resolve_budget("export", revision_budget={"row_cap": 200_001})


def test_budget_export_has_no_page_and_preview_rejects_runtime() -> None:
    with pytest.raises(InvalidRequest):
        resolve_budget("export", runtime={"page_size": 1})
    with pytest.raises(InvalidRequest):
        resolve_budget("preview", runtime={"timeout_ms": 1})
    with pytest.raises(InvalidRequest):
        resolve_budget("preview", offset=1)
    with pytest.raises(InvalidRequest):
        resolve_budget("export", offset=1)


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"connection_max_concurrency": 33},
        {"max_concurrent_runs": 17},
    ],
)
def test_budget_rejects_concurrency_above_contract_ceiling(
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(InvalidRequest):
        resolve_budget("view", **kwargs)


def test_terminal_outcome_carries_the_winner_observed_duration() -> None:
    outcome = TerminalOutcome("succeeded", "complete", None, duration_ms=37)
    assert outcome.duration_ms == 37


def _sort_contract() -> tuple[list[RevisionColumn], list[SortContractItem]]:
    columns = [
        RevisionColumn("title", sortable=True, is_key=False),
        RevisionColumn("id", sortable=True, is_key=True),
        RevisionColumn("hidden", sortable=False, is_key=False),
    ]
    contract = [
        SortContractItem("title", "asc", "last", tie_breaker=False),
        SortContractItem("id", "asc", "last", tie_breaker=True),
    ]
    return columns, contract


def test_sort_normalization_default_key_only_and_client_key_direction() -> None:
    columns, contract = _sort_contract()
    assert normalize_sort([], columns, contract) == [
        RunSortItem("title", "asc", "last"),
        RunSortItem("id", "asc", "last"),
    ]
    suffix = [RunSortItem("id", "asc", "last")]
    assert (
        normalize_sort([RunSortItem("id", "desc", "first")], columns, contract)
        == suffix
    )
    assert normalize_sort(
        [RunSortItem("title", "desc", "first"), RunSortItem("id", "desc", "first")],
        columns,
        contract,
    ) == [RunSortItem("title", "desc", "first"), *suffix]


def test_sort_normalization_appends_each_tie_breaker_once_in_contract_order() -> None:
    columns = [
        RevisionColumn("title", sortable=True, is_key=False),
        RevisionColumn("region", sortable=True, is_key=True),
        RevisionColumn("id", sortable=True, is_key=True),
    ]
    contract = [
        SortContractItem("region", "desc", "first", tie_breaker=True),
        SortContractItem("id", "asc", "last", tie_breaker=True),
    ]
    assert normalize_sort(
        [
            RunSortItem("title", "asc", "last"),
            RunSortItem("id", "desc", "first"),
            RunSortItem("region", "asc", "last"),
        ],
        columns,
        contract,
    ) == [
        RunSortItem("title", "asc", "last"),
        RunSortItem("region", "desc", "first"),
        RunSortItem("id", "asc", "last"),
    ]


@pytest.mark.parametrize(
    "items",
    [
        [RunSortItem("title", "asc", "last")] * 17,
        [RunSortItem("title", "asc", "last"), RunSortItem("title", "desc", "first")],
        [RunSortItem("missing", "asc", "last")],
        [RunSortItem("hidden", "asc", "last")],
        [RunSortItem("title", "up", "last")],
        [RunSortItem("title", "asc", "middle")],
    ],
)
def test_sort_normalization_refuses_every_invalid_shape(
    items: list[RunSortItem],
) -> None:
    columns, contract = _sort_contract()
    with pytest.raises(InvalidParameter) as caught:
        normalize_sort(items, columns, contract)
    assert caught.value.details.name == "sort"


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> str:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


def _seed_run_fk_rows(
    conn: psycopg.Connection[tuple[object, ...]],
) -> tuple[int, int, int, int]:
    user_row = conn.execute(
        "INSERT INTO app_user (login, display_name, role, password_hash) "
        "VALUES ('s3b1-user', 'S3b1 user', 'admin', '$argon2id$fixture') RETURNING id"
    ).fetchone()
    connection_row = conn.execute(
        "INSERT INTO connection (name, host, dbname, username, secret_provider, "
        "secret_payload) VALUES ('s3b1-connection', 'db.example.test', 'target', "
        "'target_user', 'env', %s) RETURNING id",
        (Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S3B1"}),),
    ).fetchone()
    assert user_row is not None and connection_row is not None
    user_id, connection_id = int(user_row[0]), int(connection_row[0])
    report_row = conn.execute(
        "INSERT INTO report (connection_id, slug, title, owner_id) "
        "VALUES (%s, 's3b1-report', 'S3b1 report', %s) RETURNING id",
        (connection_id, user_id),
    ).fetchone()
    assert report_row is not None
    report_id = int(report_row[0])
    conn.execute(
        "INSERT INTO report_draft (report_id, sql_text, updated_by) VALUES (%s, %s, %s)",
        (report_id, "SELECT 1", user_id),
    )
    revision_row = conn.execute(
        "INSERT INTO report_revision (report_id, revision_no, seal_idempotency_key, "
        "source_draft_version, sql_text, sql_hash, bind_sql, visualization, sort_contract, "
        "budget, export_budget, export_allowed, param_contract_hash, schema_fingerprint, "
        "sealed_by) VALUES (%s, 1, 's3b1-seal', 1, 'SELECT 1', %s, 'SELECT 1', 'table', "
        "%s, %s, %s, true, %s, %s, %s) RETURNING id",
        (
            report_id,
            hashlib.sha256(b"SELECT 1").hexdigest(),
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
            Jsonb({}),
            "0" * 64,
            "1" * 64,
            user_id,
        ),
    ).fetchone()
    assert revision_row is not None
    conn.commit()
    return user_id, connection_id, int(revision_row[0]), report_id


def _run_create(user_id: int, connection_id: int, revision_id: int) -> RunCreate:
    return RunCreate(
        user_id=user_id,
        kind="view",
        revision_id=revision_id,
        draft_id=None,
        connection_id=connection_id,
        params_hash="a" * 64,
        budget=resolve_budget("view"),
        sql_text="SELECT 1",
    )


def test_run_lifecycle_create_every_terminal_and_constraints(db_url: str) -> None:
    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, draft_id = _seed_run_fk_rows(conn)
        creations = {
            "view": _run_create(user_id, connection_id, revision_id),
            "drill": RunCreate(
                user_id,
                "drill",
                revision_id,
                None,
                connection_id,
                "a" * 64,
                resolve_budget("drill"),
                "SELECT 1",
            ),
            "export": RunCreate(
                user_id,
                "export",
                revision_id,
                None,
                connection_id,
                "a" * 64,
                resolve_budget("export"),
                "SELECT 1",
            ),
            "preview": RunCreate(
                user_id,
                "preview",
                None,
                draft_id,
                connection_id,
                "a" * 64,
                resolve_budget("preview"),
                "SELECT 1",
            ),
        }
        created_rows = {
            kind: create_run(conn, request) for kind, request in creations.items()
        }
        created = created_rows["view"]
        assert created.status == "running"
        assert created.deadline_at > created.started_at
        assert created.sql_hash == hashlib.sha256(b"SELECT 1").hexdigest()
        assert {row.status for row in created_rows.values()} == {"running"}
        outcomes = (
            TerminalOutcome("succeeded", "complete", None, duration_ms=37),
            TerminalOutcome("succeeded", "complete_empty", None),
            TerminalOutcome("succeeded", "truncated", None),
            TerminalOutcome("failed", None, "invalid_parameter"),
            TerminalOutcome("failed", None, "denied"),
            TerminalOutcome("failed", None, "sql_rejected"),
            TerminalOutcome("failed", None, "timeout"),
            TerminalOutcome("failed", None, "byte_cap"),
            TerminalOutcome("failed", None, "queue_timeout"),
            TerminalOutcome("failed", None, "schema_drift"),
            TerminalOutcome("failed", None, "draft_conflict"),
            TerminalOutcome("failed", None, "connection"),
            TerminalOutcome("failed", None, "driver"),
            TerminalOutcome("cancelled", None, "cancelled"),
        )
        duration_trace: UUID | None = None
        for outcome in outcomes:
            run = create_run(conn, _run_create(user_id, connection_id, revision_id))
            assert finish_run(conn, run.trace_id, outcome) is not None
            if outcome.duration_ms == 37:
                duration_trace = run.trace_id
        assert duration_trace is not None
        duration_row = conn.execute(
            "SELECT duration_ms FROM run WHERE trace_id = %s",
            (duration_trace,),
        ).fetchone()
        assert duration_row is not None
        assert duration_row[0] == 37
        with pytest.raises(InvalidRequest):
            finish_run(
                conn,
                created.trace_id,
                TerminalOutcome("failed", None, "cancelled"),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO run (trace_id, user_id, revision_id, draft_id, connection_id, "
                "kind, params_hash, budget, deadline_at, sql_hash) VALUES "
                "(gen_random_uuid(), %s, NULL, %s, %s, 'view', %s, %s, "
                "clock_timestamp() + interval '1 second', %s)",
                (user_id, revision_id, connection_id, "a" * 64, Jsonb({}), "b" * 64),
            )
        conn.rollback()


def test_create_run_recovers_lost_commit_ack_by_trace_without_second_insert(
    db_url: str,
) -> None:
    class LostCommitAcknowledgement:
        def __init__(self, connection: psycopg.Connection[tuple[object, ...]]) -> None:
            self.connection = connection

        def execute(self, query: str, params: tuple[object, ...] = ()) -> object:
            return self.connection.execute(query, params)

        def commit(self) -> None:
            self.connection.commit()
            raise psycopg.OperationalError("lost commit acknowledgement")

        def rollback(self) -> None:
            self.connection.rollback()

    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(conn)
        request = _run_create(user_id, connection_id, revision_id)
        recovery = psycopg.connect(db_url)
        try:
            recovered = create_run(
                connection=LostCommitAcknowledgement(conn),
                request=request,
                recovery_connection=lambda: recovery,
            )
            count_row = recovery.execute(
                "SELECT count(*) FROM run WHERE trace_id = %s", (request.trace_id,)
            ).fetchone()
        finally:
            recovery.close()
    assert recovered.trace_id == request.trace_id
    assert count_row == (1,)


def test_create_run_fails_closed_when_assist_cannot_be_recovered() -> None:
    class UnavailableAssist:
        def execute(self, query: str, params: tuple[object, ...] = ()) -> object:
            raise psycopg.OperationalError("assist unavailable")

        def commit(self) -> None:
            raise AssertionError("commit is unreachable")

        def rollback(self) -> None:
            return None

    def unavailable_recovery() -> UnavailableAssist:
        raise psycopg.OperationalError("recovery connection unavailable")

    request = _run_create(user_id=1, connection_id=1, revision_id=1)
    with pytest.raises(AssistUnavailable) as caught:
        create_run(
            connection=UnavailableAssist(),
            request=request,
            recovery_connection=unavailable_recovery,
        )
    assert caught.value.error_class == "service_unavailable"


def test_run_terminal_compare_and_set_and_reaper_order_both_ways(db_url: str) -> None:
    with psycopg.connect(db_url) as writer:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(writer)
        first = create_run(writer, _run_create(user_id, connection_id, revision_id))
        cutoff = first.deadline_at + timedelta(microseconds=1)
    with (
        psycopg.connect(db_url) as reaper_conn,
        psycopg.connect(db_url) as completion_conn,
    ):
        assert reap_runs(reaper_conn, cutoff=cutoff) == [first.trace_id]
        assert (
            finish_run(
                completion_conn,
                first.trace_id,
                TerminalOutcome("succeeded", "complete", None),
            )
            is None
        )
        first_outcome = reaper_conn.execute(
            "SELECT status, error_class, row_count, byte_count FROM run WHERE trace_id = %s",
            (first.trace_id,),
        ).fetchone()
        assert first_outcome == ("aborted", "deadline_reaper", 0, 0)
    with psycopg.connect(db_url) as writer:
        second = create_run(writer, _run_create(user_id, connection_id, revision_id))
    with (
        psycopg.connect(db_url) as completion_conn,
        psycopg.connect(db_url) as reaper_conn,
    ):
        assert (
            finish_run(
                completion_conn,
                second.trace_id,
                TerminalOutcome("succeeded", "complete", None),
            )
            is not None
        )
        assert second.trace_id not in reap_runs(
            reaper_conn, cutoff=second.deadline_at + timedelta(microseconds=1)
        )
        second_outcome = completion_conn.execute(
            "SELECT status, error_class, row_count, byte_count FROM run WHERE trace_id = %s",
            (second.trace_id,),
        ).fetchone()
        assert second_outcome == ("succeeded", None, 0, 0)


def test_reaper_keeps_deadline_at_cutoff_and_terminal_row(db_url: str) -> None:
    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(conn)
        before_cutoff = create_run(
            conn, _run_create(user_id, connection_id, revision_id)
        )
        at_cutoff = create_run(conn, _run_create(user_id, connection_id, revision_id))
        after_cutoff = create_run(
            conn, _run_create(user_id, connection_id, revision_id)
        )
        terminal = create_run(conn, _run_create(user_id, connection_id, revision_id))
        cutoff = at_cutoff.deadline_at
        conn.execute(
            "UPDATE run SET deadline_at = %s WHERE trace_id = %s",
            (cutoff - timedelta(microseconds=1), before_cutoff.trace_id),
        )
        conn.execute(
            "UPDATE run SET deadline_at = %s WHERE trace_id = %s",
            (cutoff, at_cutoff.trace_id),
        )
        conn.execute(
            "UPDATE run SET deadline_at = %s WHERE trace_id = %s",
            (cutoff + timedelta(microseconds=1), after_cutoff.trace_id),
        )
        conn.commit()
        assert finish_run(
            conn, terminal.trace_id, TerminalOutcome("cancelled", None, "cancelled")
        )
        assert reap_runs(conn, cutoff=cutoff) == [before_cutoff.trace_id]
        rows = conn.execute(
            "SELECT trace_id, status, error_class FROM run WHERE trace_id IN (%s, %s, %s, %s)",
            (
                before_cutoff.trace_id,
                at_cutoff.trace_id,
                after_cutoff.trace_id,
                terminal.trace_id,
            ),
        ).fetchall()
    outcome_by_trace = {row[0]: row[1:] for row in rows}
    assert outcome_by_trace == {
        before_cutoff.trace_id: ("aborted", "deadline_reaper"),
        at_cutoff.trace_id: ("running", None),
        after_cutoff.trace_id: ("running", None),
        terminal.trace_id: ("cancelled", "cancelled"),
    }
    assert "clock_timestamp()" not in _REAPER_SQL


def test_si17_library_sentinel_not_stored_or_logged(
    caplog: pytest.LogCaptureFixture, db_url: str
) -> None:
    sentinel = "s3b1-distinctive-parameter-sentinel"
    specs = [_spec("filter", "text")]
    caplog.set_level(logging.DEBUG)
    prepared = prepare_parameters({"filter": sentinel}, specs)
    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(conn)
        created = create_run(
            conn,
            RunCreate(
                user_id=user_id,
                kind="view",
                revision_id=revision_id,
                draft_id=None,
                connection_id=connection_id,
                params_hash=prepared.params_hash,
                budget=resolve_budget("view"),
                sql_text="SELECT 1",
            ),
        )
        row = conn.execute(
            "SELECT params_hash, budget, sql_hash FROM run WHERE trace_id = %s",
            (created.trace_id,),
        ).fetchone()
    assert row is not None
    assert sentinel not in repr(row)
    assert sentinel not in caplog.text
    with pytest.raises(InvalidParameter) as caught:
        prepare_parameters({"filter": sentinel}, [_spec("filter", "integer")])
    assert sentinel not in str(caught.value)
    assert sentinel not in repr(caught.value.details.as_dict())

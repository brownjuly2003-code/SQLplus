"""Regression coverage for S3b1 repair pass 1."""

from __future__ import annotations

import psycopg
import pytest
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_execution_s3b1 import _run_create, _seed_run_fk_rows

from sqlplus.execution import (
    AssistUnavailable,
    InvalidParameter,
    ParameterSpec,
    RunCreate,
    TerminalOutcome,
    adapt_parameters,
    adapt_prepared,
    create_run,
    finish_run,
    prepare_parameter_hash,
    resolve_budget,
)


def _spec(name: str, pg_type: str, **kwargs: object) -> ParameterSpec:
    return ParameterSpec(
        name,
        pg_type,
        {
            "text": "text",
            "smallint": "number",
            "integer": "number",
            "bigint": "number",
            "numeric": "number",
            "boolean": "boolean",
            "date": "date",
            "timestamptz": "datetime",
            "uuid": "text",
        }[pg_type],
        **kwargs,
    )


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> str:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


def test_f_s3b1_1_create_requires_idle_connection_and_separate_recovery(
    db_url: str,
) -> None:
    class CommitFails:
        def __init__(self, connection: psycopg.Connection[tuple[object, ...]]) -> None:
            self.connection = connection

        @property
        def info(self) -> object:
            return self.connection.info

        def execute(self, query: str, params: tuple[object, ...] = ()) -> object:
            return self.connection.execute(query, params)

        def commit(self) -> None:
            raise psycopg.OperationalError("commit unavailable")

        def rollback(self) -> None:
            self.connection.rollback()

    class LostAcknowledgement(CommitFails):
        def commit(self) -> None:
            self.connection.commit()
            raise psycopg.OperationalError("lost acknowledgement")

    with psycopg.connect(db_url) as writer:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(writer)
        idle_request = _run_create(user_id, connection_id, revision_id)
        with writer.transaction():
            with pytest.raises(psycopg.ProgrammingError):
                create_run(writer, idle_request)
            with psycopg.connect(db_url) as observer:
                assert observer.execute(
                    "SELECT count(*) FROM run WHERE trace_id = %s",
                    (idle_request.trace_id,),
                ).fetchone() == (0,)

        with pytest.raises(AssistUnavailable):
            create_run(
                CommitFails(writer),
                _run_create(user_id, connection_id, revision_id),
            )

        recovery = psycopg.connect(db_url)
        try:
            request = _run_create(user_id, connection_id, revision_id)
            recovered = create_run(
                LostAcknowledgement(writer),
                request,
                recovery_connection=lambda: recovery,
            )
        finally:
            recovery.close()
    assert recovered.trace_id == request.trace_id


def test_f_s3b1_15_closed_or_broken_assist_is_unavailable_before_insert(
    db_url: str,
) -> None:
    with psycopg.connect(db_url) as seed:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(seed)

    closed_writer = psycopg.connect(db_url)
    closed_request = _run_create(user_id, connection_id, revision_id)
    closed_writer.close()
    with pytest.raises(AssistUnavailable):
        create_run(closed_writer, closed_request)

    with (
        psycopg.connect(db_url) as writer,
        psycopg.connect(db_url) as terminator,
        psycopg.connect(db_url) as observer,
    ):
        broken_request = _run_create(user_id, connection_id, revision_id)
        backend_pid = writer.info.backend_pid
        assert terminator.execute(
            "SELECT pg_terminate_backend(%s)", (backend_pid,)
        ).fetchone() == (True,)
        terminator.commit()
        with pytest.raises(psycopg.OperationalError):
            writer.execute("SELECT 1")
        assert writer.broken
        with pytest.raises(AssistUnavailable):
            create_run(writer, broken_request)

        for request in (closed_request, broken_request):
            assert observer.execute(
                "SELECT count(*) FROM run WHERE trace_id = %s", (request.trace_id,)
            ).fetchone() == (0,)


def test_f_s3b1_2_prepare_hash_before_adaptation_and_finish_failed_run(
    db_url: str,
) -> None:
    specs = [_spec("p", "integer")]
    prepared = prepare_parameter_hash({"p": "wrong-type"}, specs)
    with pytest.raises(TypeError):
        prepared.normalized["other"] = "value"  # type: ignore[index]
    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(conn)
        created = create_run(
            conn,
            RunCreate(
                user_id,
                "view",
                revision_id,
                None,
                connection_id,
                prepared.params_hash,
                resolve_budget("view"),
                "SELECT 1",
            ),
        )
        with pytest.raises(InvalidParameter) as caught:
            adapt_prepared(prepared, specs)
        assert caught.value.details.name == "p"
        assert (
            finish_run(
                conn,
                created.trace_id,
                TerminalOutcome("failed", None, "invalid_parameter"),
            )
            is not None
        )
        row = conn.execute(
            "SELECT params_hash, status, error_class FROM run WHERE trace_id = %s",
            (created.trace_id,),
        ).fetchone()
    assert row == (prepared.params_hash, "failed", "invalid_parameter")
    assert "wrong-type" not in repr(row)


def test_f_s3b1_3_timestamptz_validates_rfc3339_before_normalization() -> None:
    spec = [_spec("p", "timestamptz")]
    for value in (
        "2026-01-01t00:00:00z",
        "2026-01-01T00:00:00.1+23:59",
        "2026-01-01T00:00:00.123456-23:59",
    ):
        assert (
            adapt_parameters({"p": value}, spec)["p"].utcoffset().total_seconds() == 0
        )
    for value in (
        "2026-01-01T00:00:00+00:99",
        "2026-01-01T00:00:00.1234567Z",
        "2026-01-01T00:00:60Z",
        "2026-01-01 00:00:00Z",
    ):
        with pytest.raises(InvalidParameter) as caught:
            adapt_parameters({"p": value}, spec)
        assert caught.value.details.name == "p"


def test_f_s3b1_4_bigint_bounds_length_before_integer_conversion() -> None:
    spec = [_spec("p", "bigint")]
    assert adapt_parameters({"p": "-9223372036854775808"}, spec)["p"] == -(2**63)
    assert adapt_parameters({"p": "9223372036854775807"}, spec)["p"] == 2**63 - 1
    with pytest.raises(InvalidParameter) as caught:
        adapt_parameters({"p": "1" * 4_301}, spec)
    assert caught.value.details.name == "p"


def test_f_s3b1_5_timestamptz_utc_overflow_is_invalid_parameter() -> None:
    spec = [_spec("p", "timestamptz")]
    for value in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"):
        assert (
            adapt_parameters({"p": value}, spec)["p"].utcoffset().total_seconds() == 0
        )
    for value in (
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
    ):
        with pytest.raises(InvalidParameter) as caught:
            adapt_parameters({"p": value}, spec)
        assert caught.value.details.name == "p"


def test_f_s3b1_6_required_passes_precede_null_and_type_adaptation() -> None:
    specs = [_spec("a", "integer", required=True), _spec("b", "integer", required=True)]
    for parameters in ({"a": None}, {"a": "x"}):
        with pytest.raises(InvalidParameter) as caught:
            adapt_parameters(parameters, specs)
        assert caught.value.details.name == "b"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"connection_budget": {"row_cap": 10}},
        {"revision_budget": {"row_cap": 10}},
    ],
)
def test_f_s3b1_7_preview_page_size_cannot_exceed_effective_row_cap(
    kwargs: dict[str, object],
) -> None:
    budget = resolve_budget("preview", **kwargs)
    assert budget.row_cap == 10
    assert budget.page_size == 10
    assert budget.remaining_row_cap == 10
    assert budget.result_cap == 10

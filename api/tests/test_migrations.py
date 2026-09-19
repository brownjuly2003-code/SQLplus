"""Alembic 0001 catalog equivalence, sql-test blocks, and round trip."""

from __future__ import annotations

import re
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import Error as PsycopgError

from pgutil import (
    DATA_MODEL,
    catalog_snapshot,
    downgrade_base,
    first_diff,
    leftover_sqlplus_objects,
    load_ddl_check,
    require_postgres,
    throwaway_database,
    upgrade_head,
)

SQLSTATE_RE = re.compile(r"^[0-9A-Z]{5}$", re.IGNORECASE)


class _ExpectedReject(Exception):
    """sql-test rejected statement failed as required; roll back the fixture."""


@pytest.fixture
def throwaway_url() -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        yield url


@pytest.fixture
def two_throwaway_urls() -> Iterator[tuple[str, str]]:
    admin = require_postgres()
    with (
        throwaway_database(admin) as url_a,
        throwaway_database(admin) as url_b,
    ):
        yield url_a, url_b


def _matches_expected(expected: str, exc: PsycopgError) -> bool:
    if SQLSTATE_RE.fullmatch(expected):
        return (exc.sqlstate or "").upper() == expected.upper()
    return exc.diag.constraint_name == expected


def test_alembic_catalog_matches_data_model_ddl(
    two_throwaway_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url_a, url_b = two_throwaway_urls
    ddl_check = load_ddl_check()
    ddl_blocks, _tests = ddl_check.extract_sql_blocks(
        DATA_MODEL.read_text(encoding="utf-8")
    )
    upgrade_sql = "\n\n".join(block.strip("\n") for block in ddl_blocks) + "\n"
    with psycopg.connect(url_a) as conn:
        conn.execute(upgrade_sql)
        conn.commit()
        snap_a = catalog_snapshot(conn)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", url_b)
    upgrade_head()
    with psycopg.connect(url_b) as conn:
        snap_b = catalog_snapshot(conn)
    if snap_a != snap_b:
        raise AssertionError(first_diff(snap_a, snap_b))


def test_data_model_sql_tests_on_migrated_database(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    upgrade_head()
    ddl_check = load_ddl_check()
    _ddl, test_blocks = ddl_check.extract_sql_blocks(
        DATA_MODEL.read_text(encoding="utf-8")
    )
    assert test_blocks, "DATA_MODEL.md yielded no sql-test blocks"
    rejected_as_expected = 0
    with psycopg.connect(throwaway_url) as conn:
        for number, block in enumerate(test_blocks, start=1):
            expected, fixture, rejected = ddl_check.split_sql_test(block)
            first_line = rejected.strip().splitlines()[0]
            try:
                with conn.transaction():
                    if fixture.strip():
                        try:
                            conn.execute(fixture)
                        except Exception as exc:
                            raise AssertionError(
                                f"sql-test {number} fixture failed; "
                                f"rejected starts with {first_line!r}"
                            ) from exc
                    try:
                        conn.execute(rejected)
                    except PsycopgError as exc:
                        if not _matches_expected(expected, exc):
                            raise AssertionError(
                                f"sql-test {number} expected {expected!r}, "
                                f"got sqlstate={exc.sqlstate!r} "
                                f"constraint={exc.diag.constraint_name!r}; "
                                f"rejected starts with {first_line!r}"
                            ) from exc
                        raise _ExpectedReject from exc
                    raise AssertionError(
                        f"sql-test {number} rejected statement succeeded; "
                        f"rejected starts with {first_line!r}"
                    )
            except _ExpectedReject:
                rejected_as_expected += 1
                continue
    assert rejected_as_expected == len(test_blocks)


def test_update_report_revision_trigger_error(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    upgrade_head()
    ddl_check = load_ddl_check()
    _ddl, test_blocks = ddl_check.extract_sql_blocks(
        DATA_MODEL.read_text(encoding="utf-8")
    )
    match = None
    for number, block in enumerate(test_blocks, start=1):
        expected, fixture, rejected = ddl_check.split_sql_test(block)
        if rejected.lstrip().upper().startswith("UPDATE REPORT_REVISION"):
            match = (number, expected, fixture, rejected)
            break
    assert match is not None, "DATA_MODEL.md has no UPDATE report_revision sql-test"
    number, expected, fixture, rejected = match
    first_line = rejected.strip().splitlines()[0]
    assert expected == "55000"
    with psycopg.connect(throwaway_url) as conn:
        try:
            with conn.transaction():
                conn.execute(fixture)
                try:
                    conn.execute(rejected)
                except PsycopgError as exc:
                    assert exc.sqlstate == "55000", (
                        f"UPDATE report_revision expected SQLSTATE 55000, "
                        f"got {exc.sqlstate!r}; rejected starts with {first_line!r}"
                    )
                    raise _ExpectedReject from exc
                raise AssertionError(
                    "UPDATE report_revision succeeded; "
                    f"rejected starts with {first_line!r}"
                )
        except _ExpectedReject:
            return


def test_alembic_upgrade_downgrade_upgrade_round_trip(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    upgrade_head()
    with psycopg.connect(throwaway_url) as conn:
        first = catalog_snapshot(conn)
    downgrade_base()
    with psycopg.connect(throwaway_url) as conn:
        leftover = leftover_sqlplus_objects(conn)
        assert leftover == [], leftover
    upgrade_head()
    with psycopg.connect(throwaway_url) as conn:
        second = catalog_snapshot(conn)
    if first != second:
        raise AssertionError(first_diff(first, second))

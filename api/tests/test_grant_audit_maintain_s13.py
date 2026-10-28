"""S13 matrix finding: grant audit and the PostgreSQL 17 MAINTAIN privilege.

PostgreSQL 17 added the MAINTAIN table privilege, also held through the
pg_maintain role: VACUUM, ANALYZE, CLUSTER, REFRESH MATERIALIZED VIEW,
REINDEX and LOCK TABLE in any mode, ACCESS EXCLUSIVE included and taken in
a read-only transaction too. Grant audit lists effective grants and warns on
write capability (docs/specs/connections.md, SEC-S2C-04), but it asked only
for the privileges PostgreSQL 16 knows: a role holding MAINTAIN alone was
absent from `tables` and did not warn. PostgreSQL 16 rejects the name
(`unrecognized privilege type`), so the audit asks for it from 17 on.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import psycopg
import pytest
from pgutil import PG_MAJOR_VAR, require_postgres, throwaway_database
from psycopg import sql
import test_targets_s2c2 as s2c2

from sqlplus import targets
from sqlplus.secrets import Keyring

keyring = s2c2.keyring

Admin = Callable[[sql.Composable | str], None]


@contextmanager
def _maintain_target(
    keyring: Keyring,
) -> Iterator[tuple[dict[str, object], Admin, str]]:
    """A database with a table, a materialized view over it and one role.

    The role has CONNECT, USAGE on `audit_fixture` and SELECT on the table;
    TEMP is revoked and the database has no functions, so only table grants
    can raise the warning.
    """
    admin_url = require_postgres()
    role = "sqlplus_test_" + os.urandom(8).hex()
    password = "s13-" + os.urandom(16).hex()
    try:
        with throwaway_database(admin_url) as target_url:
            host, port, dbname = s2c2._target_params(target_url)

            def admin(statement: sql.Composable | str) -> None:
                with psycopg.connect(target_url, autocommit=True) as conn:
                    conn.execute(statement)

            with psycopg.connect(target_url, autocommit=True) as conn:
                conn.execute(
                    sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                        sql.Identifier(dbname)
                    )
                )
                conn.execute("CREATE SCHEMA audit_fixture")
                conn.execute("CREATE TABLE audit_fixture.items (id integer)")
                conn.execute(
                    "CREATE MATERIALIZED VIEW audit_fixture.totals"
                    " AS SELECT count(*) AS n FROM audit_fixture.items"
                )
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
                for statement in (
                    "GRANT CONNECT ON DATABASE {db} TO {role}",
                    "GRANT USAGE ON SCHEMA audit_fixture TO {role}",
                    "GRANT SELECT ON audit_fixture.items TO {role}",
                ):
                    conn.execute(
                        sql.SQL(statement).format(
                            db=sql.Identifier(dbname), role=sql.Identifier(role)
                        )
                    )
            row = s2c2._row(
                keyring,
                password,
                row_id=1301,
                host=host,
                port=port,
                dbname=dbname,
                username=role,
                max_concurrency=1,
            )
            yield row, admin, role
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def _audit(row: dict[str, object], keyring: Keyring) -> dict[str, object]:
    return asyncio.run(targets.grant_audit(row, keyring))


def _require_maintain() -> None:
    """require_postgres() holds the server to SQLPLUS_TEST_PG_MAJOR."""
    require_postgres()
    if int(os.environ.get(PG_MAJOR_VAR, "16")) < 17:
        pytest.skip("MAINTAIN and pg_maintain exist from PostgreSQL 17")


def test_a_select_only_role_does_not_warn(keyring: Keyring) -> None:
    """Every version: the query of the server's version keeps a minimal role clean."""
    with _maintain_target(keyring) as (row, _admin, _role):
        audit = _audit(row, keyring)
    assert audit["tables"] == [
        {"name": "audit_fixture.items", "privileges": ["SELECT"]}
    ]
    assert audit["write_capability_warning"] is False


def test_maintain_alone_is_listed_and_warns(keyring: Keyring) -> None:
    _require_maintain()
    with _maintain_target(keyring) as (row, admin, role):
        admin(
            sql.SQL("GRANT MAINTAIN ON audit_fixture.totals TO {}").format(
                sql.Identifier(role)
            )
        )
        audit = _audit(row, keyring)
    assert audit["tables"] == [
        {"name": "audit_fixture.items", "privileges": ["SELECT"]},
        {"name": "audit_fixture.totals", "privileges": ["MAINTAIN"]},
    ]
    assert audit["write_capability_warning"] is True


def test_pg_maintain_membership_is_listed_on_every_table_and_warns(
    keyring: Keyring,
) -> None:
    _require_maintain()
    with _maintain_target(keyring) as (row, admin, role):
        admin(sql.SQL("GRANT pg_maintain TO {}").format(sql.Identifier(role)))
        audit = _audit(row, keyring)
    assert audit["tables"] == [
        {"name": "audit_fixture.items", "privileges": ["MAINTAIN", "SELECT"]},
        {"name": "audit_fixture.totals", "privileges": ["MAINTAIN"]},
    ]
    assert audit["write_capability_warning"] is True


def test_the_query_asks_for_maintain_only_from_postgresql_17() -> None:
    """The dev gate runs on 16: this keeps the 17+ query under test there."""
    for version in (160000, 160015, 169999):
        assert "MAINTAIN" not in targets._audit_tables_sql(version)
    for version in (170000, 170011, 180006):
        query = targets._audit_tables_sql(version)
        assert query.count("has_table_privilege(c.oid, 'MAINTAIN')") == 2

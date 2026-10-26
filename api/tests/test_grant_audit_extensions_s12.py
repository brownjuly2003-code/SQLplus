"""Review 2026-10-24, finding 3: grant audit and the connections DISCARD ALL keeps.

DISCARD ALL leaves dblink and postgres_fdw connections of a pooled session
open (docs/SECURITY.md, residual of S12-TARGET-02). A run reaches a dblink
connection only through a function the target role may execute: the
validator denies a direct dblink* call, so it is an extension function or a
wrapper over one. Grant audit lists every such function and sets
write_capability_warning, so it carries no flag for an installed extension:
one whose functions the role cannot execute gives a run nothing. A foreign
table is a SELECT grant; its cached connection belongs to the one user
mapping every lease of the pool uses.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import psycopg
import pytest
from pgutil import require_postgres, throwaway_database
from psycopg import sql
import test_targets_s2c2 as s2c2

from sqlplus import targets
from sqlplus.secrets import Keyring

keyring = s2c2.keyring

Admin = Callable[[sql.Composable | str], None]


@contextmanager
def _extension_target(
    keyring: Keyring,
) -> Iterator[tuple[dict[str, object], Admin, str]]:
    """A database with dblink and postgres_fdw in schema `ext` and one role.

    The role has CONNECT, USAGE on `ext` and `audit_fixture`, and SELECT on
    one table; TEMP is revoked, so only functions can raise the warning.
    """
    admin_url = require_postgres()
    role = "sqlplus_test_" + os.urandom(8).hex()
    password = "s12-" + os.urandom(16).hex()
    try:
        with throwaway_database(admin_url) as target_url:
            host, port, dbname = s2c2._target_params(target_url)

            def admin(statement: sql.Composable | str) -> None:
                with psycopg.connect(target_url, autocommit=True) as conn:
                    conn.execute(statement)

            with psycopg.connect(target_url, autocommit=True) as conn:
                available = {
                    name
                    for (name,) in conn.execute(
                        "SELECT name FROM pg_available_extensions"
                        " WHERE name IN ('dblink', 'postgres_fdw')"
                    )
                }
                if available != {"dblink", "postgres_fdw"}:
                    pytest.fail("the target cluster lacks dblink or postgres_fdw")
                conn.execute(
                    sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                        sql.Identifier(dbname)
                    )
                )
                conn.execute("CREATE SCHEMA ext")
                conn.execute("CREATE EXTENSION dblink SCHEMA ext")
                conn.execute("CREATE EXTENSION postgres_fdw SCHEMA ext")
                conn.execute("CREATE SCHEMA audit_fixture")
                conn.execute("CREATE TABLE audit_fixture.items (id integer)")
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
                for statement in (
                    "GRANT CONNECT ON DATABASE {db} TO {role}",
                    "GRANT USAGE ON SCHEMA ext, audit_fixture TO {role}",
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
                row_id=830,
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


def _names(entries: object) -> set[str]:
    assert isinstance(entries, list)
    return {str(entry["name"]) for entry in entries}


def test_executable_extension_functions_are_listed_and_warn(keyring: Keyring) -> None:
    with _extension_target(keyring) as (row, _admin, _role):
        audit = _audit(row, keyring)
    assert {
        "ext.dblink(text,text)",
        "ext.dblink_connect(text,text)",
        "ext.dblink_disconnect(text)",
        "ext.postgres_fdw_disconnect_all()",
    } <= _names(audit["functions"])
    assert audit["write_capability_warning"] is True


def test_an_installed_extension_the_role_cannot_execute_does_not_warn(
    keyring: Keyring,
) -> None:
    with _extension_target(keyring) as (row, admin, _role):
        admin("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ext FROM PUBLIC")
        audit = _audit(row, keyring)
    assert audit["functions"] == []
    assert audit["tables"] == [
        {"name": "audit_fixture.items", "privileges": ["SELECT"]}
    ]
    assert audit["write_capability_warning"] is False


def test_a_security_definer_wrapper_over_dblink_is_listed_and_warns(
    keyring: Keyring,
) -> None:
    with _extension_target(keyring) as (row, admin, role):
        admin("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ext FROM PUBLIC")
        admin(
            "CREATE FUNCTION audit_fixture.remote_count(conn text) RETURNS bigint"
            " LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog"
            " AS $$ SELECT count(*) FROM ext.dblink(conn, 'SELECT 1') AS t(x integer) $$"
        )
        admin("REVOKE ALL ON FUNCTION audit_fixture.remote_count(text) FROM PUBLIC")
        admin(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION audit_fixture.remote_count(text) TO {}"
            ).format(sql.Identifier(role))
        )
        audit = _audit(row, keyring)
    assert audit["functions"] == [
        {"name": "audit_fixture.remote_count(text)", "privileges": ["EXECUTE"]}
    ]
    assert audit["write_capability_warning"] is True


def test_a_foreign_table_is_a_select_grant_without_warning(keyring: Keyring) -> None:
    with _extension_target(keyring) as (row, admin, role):
        admin("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ext FROM PUBLIC")
        admin(
            "CREATE SERVER audit_loop FOREIGN DATA WRAPPER postgres_fdw"
            " OPTIONS (dbname 'unused')"
        )
        admin(
            sql.SQL("CREATE USER MAPPING FOR {} SERVER audit_loop").format(
                sql.Identifier(role)
            )
        )
        admin(
            "CREATE FOREIGN TABLE audit_fixture.remote_items (id integer)"
            " SERVER audit_loop"
        )
        admin(
            sql.SQL("GRANT SELECT ON audit_fixture.remote_items TO {}").format(
                sql.Identifier(role)
            )
        )
        audit = _audit(row, keyring)
    assert audit["tables"] == [
        {"name": "audit_fixture.items", "privileges": ["SELECT"]},
        {"name": "audit_fixture.remote_items", "privileges": ["SELECT"]},
    ]
    assert audit["functions"] == []
    assert audit["write_capability_warning"] is False

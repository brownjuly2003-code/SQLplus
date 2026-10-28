"""PostgreSQL helpers for S2a2 tests. Never drop a name outside the guard."""

from __future__ import annotations

import importlib.util
import os
import re
import secrets
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.conninfo import conninfo_to_dict

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parent
DDL_CHECK = REPO_ROOT / "tools" / "ddl_check.py"
DATA_MODEL = REPO_ROOT / "docs" / "DATA_MODEL.md"
ALEMBIC_INI = API_ROOT / "alembic.ini"

NAME_RE = re.compile(r"^sqlplus_test_[0-9a-f]{16}$")
DEFAULT_ADMIN_URL = "postgresql://postgres@localhost:5432/postgres"
SKIP_PG_VAR = "SQLPLUS_TEST_SKIP_PG"
ADMIN_URL_VAR = "SQLPLUS_TEST_ADMIN_URL"
# ADR-001: target databases 16-18. Dev runs on 16; 17 and 18 are the S13
# matrix clusters of env/pg_matrix.py, selected together with the admin URL.
PG_MAJOR_VAR = "SQLPLUS_TEST_PG_MAJOR"
PG_MAJORS = ("16", "17", "18")
UNREACHABLE = (
    "PostgreSQL is unreachable for SQLplus tests. "
    "Admin URL defaults to postgresql://postgres@localhost:5432/postgres "
    "(password via pgpass, never in the URL). "
    "Set SQLPLUS_TEST_ADMIN_URL to override host/port. "
    "Opt out with SQLPLUS_TEST_SKIP_PG=1."
)


def load_ddl_check():
    spec = importlib.util.spec_from_file_location("ddl_check_s2a2", DDL_CHECK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def alembic_config() -> Config:
    return Config(str(ALEMBIC_INI))


def target_host_port() -> tuple[str, int]:
    params = conninfo_to_dict(os.environ.get(ADMIN_URL_VAR, DEFAULT_ADMIN_URL))
    return str(params.get("host") or "localhost"), int(params.get("port") or 5432)


def require_postgres() -> str:
    if os.environ.get(SKIP_PG_VAR) == "1":
        pytest.skip("SQLPLUS_TEST_SKIP_PG=1: PostgreSQL tests opted out")
    major = os.environ.get(PG_MAJOR_VAR, "16")
    if major not in PG_MAJORS:
        pytest.fail(f"{PG_MAJOR_VAR} must be 16, 17 or 18, got {major!r}")
    admin_url = os.environ.get(ADMIN_URL_VAR, DEFAULT_ADMIN_URL)
    try:
        with psycopg.connect(admin_url, connect_timeout=3) as conn:
            row = conn.execute("SHOW server_version_num").fetchone()
            if row is None:
                pytest.fail(UNREACHABLE)
            version = int(row[0])
    except pytest.skip.Exception:
        raise
    except Exception:
        pytest.fail(UNREACHABLE)
    if version // 10000 != int(major):
        pytest.fail(
            f"PostgreSQL tests require version {major} "
            f"(server_version_num={version}, {PG_MAJOR_VAR})"
        )
    return admin_url


def database_url(admin_url: str, name: str) -> str:
    params = conninfo_to_dict(admin_url)
    user = params.get("user") or "postgres"
    host = params.get("host") or "localhost"
    port = params.get("port") or "5432"
    return f"postgresql://{user}@{host}:{port}/{name}"


def _drop_database(conn: psycopg.Connection, name: str) -> None:
    if not NAME_RE.fullmatch(name):
        raise RuntimeError("refusing DROP DATABASE for a name outside sqlplus_test_%")
    conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@contextmanager
def throwaway_database(admin_url: str) -> Iterator[str]:
    name = "sqlplus_test_" + secrets.token_hex(8)
    if not NAME_RE.fullmatch(name):
        raise RuntimeError("generated database name failed the sqlplus_test_ guard")
    conn = psycopg.connect(admin_url, autocommit=True, connect_timeout=3)
    try:
        conn.execute(
            f"CREATE DATABASE \"{name}\" LOCALE_PROVIDER icu ICU_LOCALE 'und' "
            "LOCALE 'C' TEMPLATE template0 ENCODING 'UTF8'"
        )
        try:
            yield database_url(admin_url, name)
        finally:
            _drop_database(conn, name)
    finally:
        conn.close()


def catalog_snapshot(conn: psycopg.Connection) -> list[tuple[str, str, str]]:
    rows = conn.execute(
        """
        SELECT kind, name, defn FROM (
          SELECT 'table'::text AS kind,
                 c.relname AS name,
                 ''::text AS defn
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'public' AND c.relkind = 'r'
            AND c.relname <> 'alembic_version'

          UNION ALL
          SELECT 'column',
                 c.relname || '.' || a.attname,
                 pg_catalog.format_type(a.atttypid, a.atttypmod)
                   || ' null='
                   || CASE WHEN a.attnotnull THEN 'n' ELSE 'y' END
                   || ' default='
                   || coalesce(pg_get_expr(ad.adbin, ad.adrelid), '')
                   || ' identity=' || a.attidentity::text
                   || ' generated=' || a.attgenerated::text
          FROM pg_attribute a
          JOIN pg_class c ON c.oid = a.attrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          LEFT JOIN pg_attrdef ad
            ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
          WHERE n.nspname = 'public' AND c.relkind = 'r'
            AND c.relname <> 'alembic_version'
            AND a.attnum > 0 AND NOT a.attisdropped

          UNION ALL
          SELECT 'constraint',
                 c.relname || '.' || con.conname,
                 pg_get_constraintdef(con.oid)
          FROM pg_constraint con
          JOIN pg_class c ON c.oid = con.conrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'public' AND c.relname <> 'alembic_version'

          UNION ALL
          SELECT 'index',
                 i.relname,
                 pg_get_indexdef(i.oid)
          FROM pg_class i
          JOIN pg_index ix ON ix.indexrelid = i.oid
          JOIN pg_class t ON t.oid = ix.indrelid
          JOIN pg_namespace n ON n.oid = t.relnamespace
          WHERE n.nspname = 'public' AND t.relname <> 'alembic_version'
            AND i.relkind = 'i'

          UNION ALL
          SELECT 'trigger',
                 c.relname || '.' || tg.tgname,
                 pg_get_triggerdef(tg.oid)
          FROM pg_trigger tg
          JOIN pg_class c ON c.oid = tg.tgrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'public' AND NOT tg.tgisinternal
            AND c.relname <> 'alembic_version'

          UNION ALL
          SELECT 'function',
                 p.proname || '('
                   || pg_get_function_identity_arguments(p.oid) || ')',
                 pg_get_functiondef(p.oid)
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
          WHERE n.nspname = 'public'

          UNION ALL
          SELECT 'enum',
                 t.typname,
                 string_agg(e.enumlabel, ',' ORDER BY e.enumsortorder)
          FROM pg_type t
          JOIN pg_namespace n ON n.oid = t.typnamespace
          JOIN pg_enum e ON e.enumtypid = t.oid
          WHERE n.nspname = 'public'
          GROUP BY t.typname

          UNION ALL
          SELECT 'domain',
                 t.typname,
                 pg_catalog.format_type(t.oid, NULL)
          FROM pg_type t
          JOIN pg_namespace n ON n.oid = t.typnamespace
          WHERE n.nspname = 'public' AND t.typtype = 'd'

          UNION ALL
          SELECT 'view',
                 c.relname,
                 pg_get_viewdef(c.oid)
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'public' AND c.relkind = 'v'
        ) snap
        ORDER BY kind, name, defn
        """
    ).fetchall()
    return [(str(kind), str(name), str(defn)) for kind, name, defn in rows]


def first_diff(
    left: list[tuple[str, str, str]], right: list[tuple[str, str, str]]
) -> str:
    n = min(len(left), len(right))
    for i in range(n):
        if left[i] != right[i]:
            lk, ln, ld = left[i]
            rk, rn, rd = right[i]
            return (
                "first differing object: "
                f"index={i} left=({lk}, {ln}, {ld}) right=({rk}, {rn}, {rd})"
            )
    extra = left[n:] or right[n:]
    side = "left" if len(left) > len(right) else "right"
    kind, name, defn = extra[0]
    return f"first differing object: extra on {side} ({kind}, {name}, {defn})"


def leftover_sqlplus_objects(conn: psycopg.Connection) -> list[tuple[str, str]]:
    rows = conn.execute(
        """
        SELECT 'table', c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r', 'v', 'm', 'c', 'S')
          AND c.relname <> 'alembic_version'
        UNION ALL
        SELECT 'function', p.proname
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public'
        UNION ALL
        SELECT 'type', t.typname
        FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = 'public'
          AND t.typtype IN ('e', 'd')
        """
    ).fetchall()
    return [(str(kind), str(name)) for kind, name in rows]


def upgrade_head() -> None:
    command.upgrade(alembic_config(), "head")


def downgrade_base() -> None:
    command.downgrade(alembic_config(), "base")

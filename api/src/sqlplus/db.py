"""Assist pool, Alembic head, and fail-closed readiness checks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from sqlplus.config import Settings
from sqlplus.log import emit

ASSIST_OK = "ok"
ASSIST_UNAVAILABLE = "unavailable"

MIGRATIONS_OK = "ok"
MIGRATIONS_MISSING = "missing"
MIGRATIONS_MISMATCH = "mismatch"
MIGRATIONS_UNKNOWN = "unknown"

_PSYCOPG_LOGGERS = ("psycopg", "psycopg.pool", "psycopg.pq")
_head_revision: str | None = None


def silence_psycopg_loggers() -> None:
    """Drop connection-error text from psycopg loggers (app/cli, not tests)."""
    for name in _PSYCOPG_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        logger.setLevel(logging.CRITICAL)


def application_head_revision() -> str:
    """Return the application's Alembic head revision (package scripts)."""
    global _head_revision
    if _head_revision is not None:
        return _head_revision
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", "sqlplus:alembic")
    head = ScriptDirectory.from_config(cfg).get_current_head()
    if head is None:
        raise RuntimeError("application has no Alembic head revision")
    _head_revision = head
    return head


def create_assist_pool(settings: Settings) -> AsyncConnectionPool:
    """Build a closed pool. Caller opens it with wait=False."""
    timeout_s = settings.ready_timeout_s
    connect_timeout = max(1, int(timeout_s) if timeout_s >= 1 else 1)
    conninfo = make_conninfo(
        settings.database_url.get_secret_value(),
        connect_timeout=connect_timeout,
    )
    return AsyncConnectionPool(
        conninfo,
        min_size=0,
        max_size=8,
        open=False,
        timeout=timeout_s,
        reconnect_timeout=timeout_s,
        name="assist",
    )


@asynccontextmanager
async def assist_connection(pool: AsyncConnectionPool | None) -> AsyncIterator[Any]:
    """Checkout from the assist pool; pool/connection failure → 503.

    PoolTimeout and PoolClosed are OperationalError subclasses. The mapped
    error carries no DSN, host or exception text (`from None`).
    """
    from sqlplus.app import service_unavailable

    if pool is None:
        raise service_unavailable()
    try:
        async with pool.connection() as conn:
            yield conn
    except (psycopg.OperationalError, psycopg.InterfaceError):
        raise service_unavailable() from None


def classify_revisions(rows: list[Any], head: str) -> str:
    """The migrations state of read `alembic_version` rows (also the CLI alerts)."""
    if not rows:
        return MIGRATIONS_MISSING
    versions = {row[0] for row in rows}
    if versions == {head}:
        return MIGRATIONS_OK
    return MIGRATIONS_MISMATCH


async def probe_ready(
    pool: AsyncConnectionPool, timeout_s: float, head: str
) -> tuple[str, str]:
    """Return (assist, migrations) from the closed state sets.

    `mismatch` only when the revision was read; `missing` only for 42P01 or
    zero rows; any other failure (checkout, timeout, lost connection,
    permission, other SQL error) fails closed as unavailable/unknown.
    """
    try:
        async with asyncio.timeout(timeout_s):
            async with pool.connection(timeout=timeout_s) as conn:
                try:
                    cursor = await conn.execute(
                        "SELECT version_num FROM alembic_version"
                    )
                    rows = await cursor.fetchall()
                except Exception as exc:
                    if getattr(exc, "sqlstate", None) == "42P01":
                        return ASSIST_OK, MIGRATIONS_MISSING
                    raise
                return ASSIST_OK, classify_revisions(list(rows), head)
    except Exception:
        return ASSIST_UNAVAILABLE, MIGRATIONS_UNKNOWN


def emit_ready_change(previous: dict[str, str] | None, checks: dict[str, str]) -> None:
    """Allowlisted event when the ready pair changes. No DSN or exception text."""
    if previous == checks:
        return
    assist = checks["assist"]
    migrations = checks["migrations"]
    if assist == ASSIST_OK and migrations == MIGRATIONS_OK:
        emit(severity="info", message_key="health.ready")
        return
    if assist == ASSIST_UNAVAILABLE:
        emit(severity="warning", message_key="assist.unavailable")
        return
    emit(severity="warning", message_key="health.not_ready")

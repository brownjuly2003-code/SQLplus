"""Safe runtime connections to a configured PostgreSQL target (S2c2)."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import math
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

import psycopg
from psycopg import AsyncConnection, pq
from psycopg._encodings import conninfo_encoding
from psycopg.waiting import Wait
from psycopg_pool import AsyncConnectionPool, PoolClosed, PoolTimeout

from sqlplus.asyncutil import shield_cleanup
from sqlplus.clock import Clock, rfc3339, utc_now
from sqlplus.config import DEFAULT_TARGET_SSLROOTCERT
from sqlplus.secrets import Keyring, SecretsUnavailable
from sqlplus.secrets import open as open_secret

# D12. Tests pass a smaller value explicitly; this is deliberately not a
# setting because target budgets must not be changed by ambient environment.
TARGET_TEST_AUDIT_TIMEOUT_S = 10.0
# A physical pool connect uses a bounded target-connect attempt. Its failure is
# handed to a waiting lease; the caller's lease bound remains independent.
POOL_CONNECT_TIMEOUT_S = 10
# S12-TARGET-03. PostgreSQL keeps a session authenticated at connect: NOLOGIN,
# REVOKE CONNECT, a new password or a replaced CA file reach new sessions only.
# No lease is issued on a pooled session older than this.
POOL_MAX_LIFETIME_S = 3600.0

_PoolFailureCode = Literal["connection", "secrets", "timeout"]


class TargetError(Exception):
    """A safe, typed target-runtime failure for the later HTTP layer."""

    error_class = "connection"
    message_key = "connection.failed"

    def __init__(self) -> None:
        super().__init__(self.message_key)


class TargetConnectionFailed(TargetError):
    """Connect, authentication, DNS, TLS, or connection-reset failure."""


class TargetTimeout(TargetError):
    """The shared D12 target test/audit budget elapsed."""

    error_class = "timeout"
    message_key = "connection.timeout"


class TargetQueueTimeout(TargetError):
    """A healthy pool had no free connection before the caller's bound."""

    error_class = "queue_timeout"
    message_key = "connection.queue_timeout"


class TargetInactive(TargetError):
    """A deactivated connection has no target lease (HTTP class is S3b)."""

    error_class = "inactive"
    message_key = "connection.inactive"


class TargetTlsRequired(TargetConnectionFailed):
    """A remote target row whose sslmode is not verify-full (S12-TARGET-01)."""

    message_key = "connection.tls_required"


def is_local_host(host: str) -> bool:
    """One loopback address, `localhost` or a Unix-domain socket directory.

    S12-TARGET-01: only such a host may use an sslmode weaker than
    verify-full. libpq takes a host starting with `/` or `@` as a socket and
    a comma-separated value as several hosts, which is never local.
    `localhost` is trusted to resolve to loopback on the API host.
    """
    if "," in host:
        return False
    if host.startswith(("/", "@")) or host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def tls_policy_allows(host: str, sslmode: str) -> bool:
    """S12-TARGET-01: a remote target is reached only with verify-full."""
    return sslmode == "verify-full" or is_local_host(host)


ENV_VAR_PREFIX = "SQLPLUS_TARGET_PASSWORD_"
ENV_VAR_MAX_LENGTH = 128
_ENV_VAR_RE = re.compile(rf"{ENV_VAR_PREFIX}[A-Z0-9_]+")


def env_var_allowed(name: str) -> bool:
    """S12-TARGET-06: an `env` secret names only a target password variable.

    Any other process variable (`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`,
    `PGPASSWORD`) is never read as a target password. `fullmatch` refuses a
    trailing newline, which `$` would let through.
    """
    return len(name) <= ENV_VAR_MAX_LENGTH and _ENV_VAR_RE.fullmatch(name) is not None


def _require_tls_policy(target: TargetConnection) -> None:
    # Before the secret is opened and before any DNS lookup or connect.
    if not tls_policy_allows(target.host, target.sslmode):
        raise TargetTlsRequired


def _error_for_failure(
    failure_code: _PoolFailureCode,
) -> TargetError | SecretsUnavailable:
    """Create a fresh safe error after the driver exception is discarded."""
    if failure_code == "secrets":
        return SecretsUnavailable()
    if failure_code == "timeout":
        return TargetTimeout()
    return TargetConnectionFailed()


@dataclass
class TargetConnectCounter:
    """Explicit test seam: count actual libpq target-connect calls only."""

    attempts: int = 0

    def record(self) -> None:
        self.attempts += 1


@dataclass(frozen=True)
class TargetConnection:
    """The runtime-relevant, write-only fields of one `connection` row."""

    id: int
    host: str
    port: int
    dbname: str
    username: str
    sslmode: str
    secret_provider: str
    secret_payload: object
    max_concurrency: int
    is_active: bool

    @classmethod
    def from_row(cls, row: Mapping[str, object] | TargetConnection) -> TargetConnection:
        if isinstance(row, cls):
            return row
        return cls(
            id=int(row["id"]),
            host=str(row["host"]),
            port=int(row["port"]),
            dbname=str(row["dbname"]),
            username=str(row["username"]),
            sslmode=str(row["sslmode"]),
            secret_provider=str(row["secret_provider"]),
            secret_payload=row["secret_payload"],
            max_concurrency=int(row["max_concurrency"]),
            is_active=bool(row["is_active"]),
        )

    def fingerprint(self) -> str:
        """Digest every reuse-relevant field without retaining secret contents."""
        material = {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "username": self.username,
            "sslmode": self.sslmode,
            "provider": self.secret_provider,
            "payload": self.secret_payload,
            "max_concurrency": self.max_concurrency,
        }
        try:
            encoded = json.dumps(
                material, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        except (TypeError, ValueError):
            # An invalid row must not convert its payload to exception text.
            encoded = b"invalid-target-payload"
        return hashlib.sha256(encoded).hexdigest()


LoadTargetRow = Callable[[], Awaitable[Mapping[str, object] | TargetConnection | None]]


def resolve_password(
    row: Mapping[str, object] | TargetConnection, keyring: Keyring
) -> str:
    """Resolve the one nonempty password accepted for a target connect."""
    target = TargetConnection.from_row(row)
    if target.secret_provider == "local_aead":
        plaintext = open_secret(
            keyring, "connection", target.id, "secret_payload", target.secret_payload
        )
        password = plaintext.get("password")
    elif target.secret_provider == "env":
        payload = target.secret_payload
        env_var = payload.get("env_var") if isinstance(payload, dict) else None
        # A row stored before S12-TARGET-06 may name any variable: refuse it
        # before the environment is read.
        if type(env_var) is not str or not env_var_allowed(env_var):
            raise SecretsUnavailable
        password = os.environ.get(env_var)
    else:
        raise SecretsUnavailable
    if type(password) is not str or password == "":
        raise SecretsUnavailable
    return password


def _connect_timeout(remaining_s: float) -> int:
    if remaining_s <= 0:
        raise TargetTimeout
    return max(2, math.ceil(remaining_s))


_VERIFYING_SSLMODES = frozenset({"verify-ca", "verify-full"})


def _connect_kwargs(
    target: TargetConnection, password: str, timeout_s: int, sslrootcert: str
) -> dict[str, object]:
    """Explicit libpq keywords; no password-bearing DSN or ambient libpq setup."""
    kwargs: dict[str, object] = {
        "host": target.host,
        # An explicit empty value wins over PGHOSTADDR and a service file:
        # psycopg puts the address it resolved for a host name or IP here,
        # and a socket directory stays a socket instead of becoming TCP.
        "hostaddr": "",
        "port": target.port,
        "dbname": target.dbname,
        "user": target.username,
        "password": password,
        "sslmode": target.sslmode,
        # S12-TARGET-01: the TLS profile is the row's and this process's, not
        # PG* variables or ~/.postgresql files: no client certificate, no GSS
        # channel in place of TLS, TLS 1.2 at least and SCRAM channel binding
        # whenever the server offers it.
        "sslcertmode": "disable",
        "gssencmode": "disable",
        # S12-TARGET-05: the server must complete SCRAM-SHA-256, so the
        # password itself never leaves (no cleartext or md5 answer to whoever
        # asks), and a server that skips authentication (trust, peer, GSS,
        # SSPI) never gets a session under the identity of the API process.
        "require_auth": "scram-sha-256",
        "ssl_min_protocol_version": "TLSv1.2",
        "channel_binding": "prefer",
        "connect_timeout": timeout_s,
        "application_name": "sqlplus",
        # An explicit empty value wins over PGOPTIONS. A nonempty password wins
        # over PGPASSWORD and pgpass, which libpq consults only when password
        # is absent; resolve_password refuses absence before this call.
        "options": "",
    }
    if target.sslmode in _VERIFYING_SSLMODES:
        # The trust anchor is SQLPLUS_TARGET_SSLROOTCERT, never PGSSLROOTCERT
        # or ~/.postgresql/root.crt. Weaker modes do not get it: given a root
        # file libpq checks the CA even for `require`, and it refuses
        # `system` below verify-full.
        kwargs["sslrootcert"] = sslrootcert
    return kwargs


class _TargetAsyncConnection(AsyncConnection[Any]):
    """Target connection with libpq's required initial write wait."""

    @classmethod
    def _connect_gen(cls, conninfo: str = "", *, timeout: float = 0.0) -> Any:
        # psycopg 3.3.5 polls immediately after connect_start(), before libpq's
        # required first write wait. That loses Windows loopback refusals; the
        # closed-port target tests protect this override on future upgrades.
        deadline = monotonic() + timeout if timeout else 0.0
        pgconn = pq.PGconn.connect_start(conninfo.encode())
        connected = False
        try:
            if pgconn.status == pq.ConnStatus.BAD:
                encoding = conninfo_encoding(conninfo)
                raise psycopg.OperationalError(
                    f"connection is bad: {pgconn.get_error_message(encoding)}",
                    pgconn=pgconn,
                )

            while True:
                ready = yield pgconn.socket, Wait.W
                if deadline and monotonic() > deadline:
                    raise psycopg.errors.ConnectionTimeout("connection timeout expired")
                if ready:
                    break

            while True:
                status = pgconn.connect_poll()
                if status in (pq.PollingStatus.READING, pq.PollingStatus.WRITING):
                    wait = Wait.R if status == pq.PollingStatus.READING else Wait.W
                    while True:
                        ready = yield pgconn.socket, wait
                        if deadline and monotonic() > deadline:
                            raise psycopg.errors.ConnectionTimeout(
                                "connection timeout expired"
                            )
                        if ready:
                            break
                elif status == pq.PollingStatus.OK:
                    break
                elif status == pq.PollingStatus.FAILED:
                    encoding = conninfo_encoding(conninfo)
                    raise psycopg.OperationalError(
                        f"connection failed: {pgconn.get_error_message(encoding)}",
                        pgconn=pgconn,
                    )
                else:
                    raise psycopg.InternalError(
                        f"unexpected poll status: {status}", pgconn=pgconn
                    )

            pgconn.nonblocking = 1
            connected = True
            return cls(pgconn)
        finally:
            if not connected:
                psycopg.errors.finish_pgconn(pgconn)


async def connect_target(
    row: Mapping[str, object] | TargetConnection,
    keyring: Keyring,
    *,
    timeout_s: float = TARGET_TEST_AUDIT_TIMEOUT_S,
    counter: TargetConnectCounter | None = None,
    sslrootcert: str = DEFAULT_TARGET_SSLROOTCERT,
) -> AsyncConnection[Any]:
    """Make one direct target connection within an explicit overall bound."""
    target = TargetConnection.from_row(row)
    _require_tls_policy(target)
    started = monotonic()
    password = resolve_password(target, keyring)
    try:
        remaining = timeout_s - (monotonic() - started)
        connect_timeout = _connect_timeout(remaining)
        if counter is not None:
            counter.record()
        try:
            async with asyncio.timeout(remaining):
                return await _TargetAsyncConnection.connect(
                    **_connect_kwargs(target, password, connect_timeout, sslrootcert)
                )
        except TimeoutError:
            raise TargetTimeout from None
        except psycopg.errors.ConnectionTimeout:
            raise TargetTimeout from None
        except psycopg.Error:
            raise TargetConnectionFailed from None
        except OSError:
            raise TargetConnectionFailed from None
    finally:
        # The only Python binding to plaintext exists over the libpq call.
        password = ""


async def connection_test(
    row: Mapping[str, object] | TargetConnection,
    keyring: Keyring,
    *,
    timeout_s: float = TARGET_TEST_AUDIT_TIMEOUT_S,
    counter: TargetConnectCounter | None = None,
    sslrootcert: str = DEFAULT_TARGET_SSLROOTCERT,
) -> dict[str, object]:
    """D12 target connectivity test. Failure is typed; success is the API DTO."""
    started = monotonic()
    conn: AsyncConnection[Any] | None = None
    try:
        conn = await connect_target(
            row, keyring, timeout_s=timeout_s, counter=counter, sslrootcert=sslrootcert
        )
        remaining = timeout_s - (monotonic() - started)
        if remaining <= 0:
            raise TargetTimeout
        try:
            async with asyncio.timeout(remaining):
                cursor = await conn.execute("SHOW server_version")
                result = await cursor.fetchone()
        except TimeoutError:
            raise TargetTimeout from None
        except psycopg.Error:
            raise TargetConnectionFailed from None
        if result is None or type(result[0]) is not str:
            raise TargetConnectionFailed
        return {
            "ok": True,
            "latency_ms": int((monotonic() - started) * 1000),
            "server_version": result[0],
        }
    finally:
        if conn is not None:
            try:
                await conn.close()
            except psycopg.Error:
                pass


async def grant_audit(
    row: Mapping[str, object] | TargetConnection,
    keyring: Keyring,
    *,
    clock: Clock = utc_now,
    timeout_s: float = TARGET_TEST_AUDIT_TIMEOUT_S,
    counter: TargetConnectCounter | None = None,
    sslrootcert: str = DEFAULT_TARGET_SSLROOTCERT,
) -> dict[str, object]:
    """D12 read-only audit of effective target privileges."""
    started = monotonic()
    conn: AsyncConnection[Any] | None = None
    try:
        conn = await connect_target(
            row, keyring, timeout_s=timeout_s, counter=counter, sslrootcert=sslrootcert
        )
        remaining = timeout_s - (monotonic() - started)
        if remaining <= 0:
            raise TargetTimeout
        try:
            async with asyncio.timeout(remaining):
                async with conn.transaction():
                    await conn.execute("SET TRANSACTION READ ONLY")
                    server_cursor = await conn.execute("SHOW server_version")
                    server = await server_cursor.fetchone()
                    flags_cursor = await conn.execute(_AUDIT_FLAGS_SQL)
                    flags = await flags_cursor.fetchone()
                    schemas_cursor = await conn.execute(_AUDIT_SCHEMAS_SQL)
                    schemas = await schemas_cursor.fetchall()
                    tables_cursor = await conn.execute(
                        _audit_tables_sql(conn.info.server_version)
                    )
                    tables = await tables_cursor.fetchall()
                    functions_cursor = await conn.execute(_AUDIT_FUNCTIONS_SQL)
                    functions = await functions_cursor.fetchall()
        except TimeoutError:
            raise TargetTimeout from None
        except psycopg.Error:
            raise TargetConnectionFailed from None
        if server is None or flags is None:
            raise TargetConnectionFailed
        return _audit_result(clock, server[0], flags, schemas, tables, functions)
    finally:
        if conn is not None:
            try:
                await conn.close()
            except psycopg.Error:
                pass


def _audit_result(
    clock: Clock,
    server_version: object,
    flags: tuple[Any, ...],
    schemas: list[tuple[Any, ...]],
    tables: list[tuple[Any, ...]],
    functions: list[tuple[Any, ...]],
) -> dict[str, object]:
    current_user, superuser, createdb, can_temp, database_create = flags
    schema_entries = _privilege_entries(schemas)
    table_entries = _privilege_entries(tables)
    function_entries = _privilege_entries(functions)
    schema_create = any("CREATE" in entry["privileges"] for entry in schema_entries)
    table_write = any(
        any(privilege != "SELECT" for privilege in entry["privileges"])
        for entry in table_entries
    )
    warning = bool(
        superuser
        or createdb
        or can_temp
        or database_create
        or schema_create
        or table_write
        or function_entries
    )
    return {
        "checked_at": rfc3339(clock()),
        "server_version": str(server_version),
        "current_user": str(current_user),
        "superuser": bool(superuser),
        "createdb": bool(createdb),
        "can_temp": bool(can_temp),
        "write_capability_warning": warning,
        "schemas": schema_entries,
        "tables": table_entries,
        "functions": function_entries,
    }


def _privilege_entries(rows: list[tuple[Any, ...]]) -> list[dict[str, object]]:
    entries = [
        {"name": str(name), "privileges": sorted(str(value) for value in privileges)}
        for name, privileges in rows
    ]
    return sorted(entries, key=lambda entry: str(entry["name"]))


_AUDIT_FLAGS_SQL = """
SELECT current_user,
       r.rolsuper,
       r.rolcreatedb,
       has_database_privilege(current_database(), 'TEMP'),
       has_database_privilege(current_database(), 'CREATE')
FROM pg_roles AS r
WHERE r.rolname = current_user
"""

_AUDIT_SCHEMAS_SQL = """
SELECT format('%I', n.nspname),
       array_remove(ARRAY[
           CASE WHEN has_schema_privilege(n.oid, 'CREATE') THEN 'CREATE' END,
           CASE WHEN has_schema_privilege(n.oid, 'USAGE') THEN 'USAGE' END
       ], NULL)
FROM pg_namespace AS n
WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
  AND n.nspname !~ '^pg_temp_'
  AND n.nspname !~ '^pg_toast_temp_'
  AND (has_schema_privilege(n.oid, 'USAGE') OR has_schema_privilege(n.oid, 'CREATE'))
"""

_AUDIT_TABLES_SQL = """
SELECT format('%I.%I', n.nspname, c.relname),
       array_remove(ARRAY[
           CASE WHEN has_table_privilege(c.oid, 'SELECT')
                     OR has_any_column_privilege(c.oid, 'SELECT') THEN 'SELECT' END,
           CASE WHEN has_table_privilege(c.oid, 'INSERT')
                     OR has_any_column_privilege(c.oid, 'INSERT') THEN 'INSERT' END,
           CASE WHEN has_table_privilege(c.oid, 'UPDATE')
                     OR has_any_column_privilege(c.oid, 'UPDATE') THEN 'UPDATE' END,
           CASE WHEN has_table_privilege(c.oid, 'DELETE') THEN 'DELETE' END,
           CASE WHEN has_table_privilege(c.oid, 'TRUNCATE') THEN 'TRUNCATE' END,
           CASE WHEN has_table_privilege(c.oid, 'REFERENCES')
                     OR has_any_column_privilege(c.oid, 'REFERENCES') THEN 'REFERENCES' END,
           CASE WHEN has_table_privilege(c.oid, 'TRIGGER') THEN 'TRIGGER' END{maintain}
       ], NULL)
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
  AND n.nspname !~ '^pg_temp_'
  AND n.nspname !~ '^pg_toast_temp_'
  AND (has_schema_privilege(n.oid, 'USAGE') OR has_schema_privilege(n.oid, 'CREATE'))
  AND (
      has_table_privilege(c.oid, 'SELECT')
      OR has_any_column_privilege(c.oid, 'SELECT')
      OR has_table_privilege(c.oid, 'INSERT')
      OR has_any_column_privilege(c.oid, 'INSERT')
      OR has_table_privilege(c.oid, 'UPDATE')
      OR has_any_column_privilege(c.oid, 'UPDATE')
      OR has_table_privilege(c.oid, 'DELETE')
      OR has_table_privilege(c.oid, 'TRUNCATE')
      OR has_table_privilege(c.oid, 'REFERENCES')
      OR has_any_column_privilege(c.oid, 'REFERENCES')
      OR has_table_privilege(c.oid, 'TRIGGER'){maintain_filter}
  )
"""

# PostgreSQL 17 added the MAINTAIN table privilege, also held through the
# pg_maintain role: VACUUM, ANALYZE, CLUSTER, REFRESH MATERIALIZED VIEW,
# REINDEX and LOCK TABLE in any mode. 16 rejects the name, so the audit asks
# for it from 17 on (S13 matrix).
_MAINTAIN_SERVER_VERSION = 170000
_MAINTAIN_PRIVILEGE = (
    ",\n           CASE WHEN has_table_privilege(c.oid, 'MAINTAIN') THEN 'MAINTAIN' END"
)
_MAINTAIN_FILTER = "\n      OR has_table_privilege(c.oid, 'MAINTAIN')"


def _audit_tables_sql(server_version: int) -> str:
    """The tables query for a `server_version_num`."""
    if server_version < _MAINTAIN_SERVER_VERSION:
        return _AUDIT_TABLES_SQL.format(maintain="", maintain_filter="")
    return _AUDIT_TABLES_SQL.format(
        maintain=_MAINTAIN_PRIVILEGE, maintain_filter=_MAINTAIN_FILTER
    )


_AUDIT_FUNCTIONS_SQL = """
SELECT p.oid::regprocedure::text, ARRAY['EXECUTE']
FROM pg_proc AS p
JOIN pg_namespace AS n ON n.oid = p.pronamespace
WHERE p.prokind IN ('f', 'p')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
  AND n.nspname !~ '^pg_temp_'
  AND n.nspname !~ '^pg_toast_temp_'
  AND (has_schema_privilege(n.oid, 'USAGE') OR has_schema_privilege(n.oid, 'CREATE'))
  AND has_function_privilege(p.oid, 'EXECUTE')
"""


def _counted_connection_class(
    counter: TargetConnectCounter,
) -> type[AsyncConnection[Any]]:
    """A per-registry class closes the connect-attempt seam over libpq."""

    class CountedTargetConnection(_TargetAsyncConnection):
        @classmethod
        async def connect(
            cls, conninfo: str = "", **kwargs: object
        ) -> CountedTargetConnection:
            counter.record()
            try:
                async with asyncio.timeout(float(kwargs["connect_timeout"])):
                    return await super().connect(conninfo, **kwargs)
            except TimeoutError:
                raise _PoolConnectTimedOut from None
            except psycopg.errors.ConnectionTimeout:
                raise _PoolConnectTimedOut from None

    return CountedTargetConnection


class _PoolConnectTimedOut(Exception):
    """A private signal discarded before it reaches the registry or caller."""


def _pool_failure_code(error: Exception) -> _PoolFailureCode:
    if isinstance(error, SecretsUnavailable):
        return "secrets"
    if isinstance(error, (TargetTimeout, _PoolConnectTimedOut)):
        return "timeout"
    return "connection"


class _TargetPool(AsyncConnectionPool[AsyncConnection[Any]]):
    """Pool variant which wakes waiters on a first physical connect failure.

    psycopg_pool normally logs driver text and schedules retry/backoff. Target
    pools must instead fail the waiting lease promptly and retire, so neither
    the raw driver error nor a later background retry reaches the process.
    """

    def __init__(
        self,
        *args: object,
        on_connect_failure: Callable[[_PoolFailureCode], Any],
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._on_target_connect_failure = on_connect_failure

    async def _add_connection(self, attempt: object, growing: bool = False) -> None:
        failure_code: _PoolFailureCode | None = None
        try:
            conn = await self._connect()
        except Exception as error:  # noqa: BLE001 - discard raw driver failure
            failure_code = _pool_failure_code(error)

        if failure_code is not None:
            async with self._lock:
                if self._nconns:
                    self._nconns -= 1
                if growing:
                    self._growing = False
                waiters = list(self._waiting)
                self._waiting.clear()
            result = self._on_target_connect_failure(failure_code)
            if hasattr(result, "__await__"):
                await result
            for waiter in waiters:
                await waiter.fail(_error_for_failure(failure_code))
            return
        await self._add_to_pool(conn)
        if growing:
            async with self._lock:
                # Match psycopg_pool 3.3.1: a lazy pool grows beyond its first
                # connection only when a client is already waiting.
                if self._nconns < self._min_size or (
                    self._nconns < self._max_size and self._waiting
                ):
                    self._growing = False
                    self._maybe_grow_pool()
                else:
                    self._growing = False


@dataclass
class _PoolEntry:
    fingerprint: str
    pool: _TargetPool
    leases: int = 0
    retired: bool = False
    failure_code: _PoolFailureCode | None = None
    close_task: asyncio.Task[None] | None = None


class TargetPoolRegistry:
    """Lazy per-connection target pools, with no admission policy of their own."""

    def __init__(
        self,
        keyring: Keyring,
        *,
        counter: TargetConnectCounter | None = None,
        sslrootcert: str = DEFAULT_TARGET_SSLROOTCERT,
    ) -> None:
        self._keyring = keyring
        self._counter = counter or TargetConnectCounter()
        self._sslrootcert = sslrootcert
        self._entries: dict[int, _PoolEntry] = {}
        self._retired: list[_PoolEntry] = []
        self._generations: dict[int, int] = {}
        self._close_tasks: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def connect_counter(self) -> TargetConnectCounter:
        return self._counter

    @property
    def sslrootcert(self) -> str:
        """The trust anchor of verify-ca/verify-full pool connects."""
        return self._sslrootcert

    async def _new_entry(self, target: TargetConnection) -> _PoolEntry:
        entry: _PoolEntry | None = None

        async def failed(failure_code: _PoolFailureCode) -> None:
            assert entry is not None
            await self._mark_failed(entry, failure_code)

        async def kwargs() -> dict[str, object]:
            _require_tls_policy(target)
            password = resolve_password(target, self._keyring)
            try:
                return _connect_kwargs(
                    target, password, POOL_CONNECT_TIMEOUT_S, self._sslrootcert
                )
            finally:
                password = ""

        async def configure(conn: AsyncConnection[Any]) -> None:
            await conn.set_autocommit(True)
            # S12-TARGET-04. psycopg notices a DISCARD only the first time it
            # runs that text: a statement it prepared later would be dropped
            # by the reset behind its back and fail on the next lease.
            conn.prepare_threshold = None

        async def reset(conn: AsyncConnection[Any]) -> None:
            # ROLLBACK keeps session state: advisory locks, prepared statements
            # and settings of a run must not reach the next lease. Connections
            # of dblink and postgres_fdw outlive DISCARD ALL too: only their own
            # disconnect functions close them (docs/SECURITY.md, S12-TARGET-02).
            await conn.execute("DISCARD ALL")

        pool = _TargetPool(
            "",
            connection_class=_counted_connection_class(self._counter),
            kwargs=kwargs,
            configure=configure,
            reset=reset,
            min_size=0,
            max_size=target.max_concurrency,
            open=False,
            timeout=POOL_CONNECT_TIMEOUT_S,
            reconnect_timeout=POOL_CONNECT_TIMEOUT_S,
            name=f"target-{target.id}",
            on_connect_failure=failed,
        )
        entry = _PoolEntry(fingerprint=target.fingerprint(), pool=pool)
        try:
            await pool.open(wait=False)
        except BaseException:
            await shield_cleanup(pool.close(timeout=1.0))
            raise
        return entry

    async def _mark_failed(
        self, entry: _PoolEntry, failure_code: _PoolFailureCode
    ) -> None:
        async with self._lock:
            entry.failure_code = failure_code
            entry.retired = True
            if self._entries.get(self._entry_id(entry)) is entry:
                del self._entries[self._entry_id(entry)]
            if entry.leases and entry not in self._retired:
                self._retired.append(entry)
            self._schedule_close_locked(entry)

    @staticmethod
    def _entry_id(entry: _PoolEntry) -> int:
        # The pool name contains only its numeric connection id.
        return int(entry.pool.name.removeprefix("target-"))

    def _retire(self, entry: _PoolEntry) -> _TargetPool:
        entry.retired = True
        if entry.leases and entry not in self._retired:
            self._retired.append(entry)
        return entry.pool

    def _schedule_close_locked(self, entry: _PoolEntry) -> asyncio.Task[None]:
        """Close once while retaining the task until its exception is retrieved."""
        if entry.close_task is not None:
            return entry.close_task
        task = asyncio.create_task(entry.pool.close(timeout=1.0))
        entry.close_task = task
        self._close_tasks.add(task)

        def discard(done: asyncio.Task[None]) -> None:
            self._close_tasks.discard(done)
            try:
                done.exception()
            except asyncio.CancelledError:
                pass

        task.add_done_callback(discard)
        return task

    async def invalidate(self, connection_id: int) -> None:
        """Retire a pool now; existing checked-out connections complete."""
        close_task: asyncio.Task[None] | None = None
        async with self._lock:
            self._generations[connection_id] = (
                self._generations.get(connection_id, 0) + 1
            )
            entry = self._entries.pop(connection_id, None)
            if entry is not None:
                self._retire(entry)
                close_task = self._schedule_close_locked(entry)
        if close_task is not None:
            await close_task

    async def _entry_for_attempt(
        self,
        connection_id: int,
        load_row: LoadTargetRow,
        deadline: float,
    ) -> tuple[_PoolEntry, int]:
        """Bind a row to a generation changed by invalidate or newer-row retirement."""
        while True:
            async with self._lock:
                if self._closed:
                    raise TargetInactive
                generation = self._generations.get(connection_id, 0)
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TargetQueueTimeout
            load_task = asyncio.create_task(load_row())
            try:
                done, _ = await asyncio.wait((load_task,), timeout=remaining)
                if not done:
                    load_task.cancel()
                    await asyncio.gather(load_task, return_exceptions=True)
                    raise TargetQueueTimeout
                loaded = load_task.result()
            except BaseException:
                if not load_task.done():
                    load_task.cancel()
                    await asyncio.gather(load_task, return_exceptions=True)
                raise

            target = TargetConnection.from_row(loaded) if loaded is not None else None
            if target is not None and target.id != connection_id:
                raise ValueError("target row id does not match connection id")

            inactive = False
            failure_code: _PoolFailureCode | None = None
            async with self._lock:
                if self._closed:
                    raise TargetInactive
                current = self._generations.get(connection_id, 0)
                if current != generation:
                    continue
                if target is None or not target.is_active:
                    entry = self._entries.pop(connection_id, None)
                    if entry is not None:
                        self._retire(entry)
                        self._schedule_close_locked(entry)
                    self._generations[connection_id] = current + 1
                    inactive = True
                else:
                    entry = self._entries.get(connection_id)
                    if entry is not None and entry.fingerprint != target.fingerprint():
                        self._entries.pop(connection_id)
                        self._retire(entry)
                        self._schedule_close_locked(entry)
                        generation = current + 1
                        self._generations[connection_id] = generation
                        entry = None
                    if entry is None:
                        entry = await self._new_entry(target)
                        self._entries[connection_id] = entry
                    failure_code = entry.failure_code
            if inactive:
                raise TargetInactive
            if failure_code is not None:
                raise _error_for_failure(failure_code)
            return entry, generation

    async def _release(self, entry: _PoolEntry, conn: AsyncConnection[Any]) -> None:
        """Return only an idle or closed connection, without replacing body errors."""
        try:
            if conn.pgconn.transaction_status in (
                pq.TransactionStatus.INTRANS,
                pq.TransactionStatus.INERROR,
            ):
                await conn.rollback()
        except psycopg.Error:
            pass
        finally:
            try:
                if conn.pgconn.transaction_status != pq.TransactionStatus.IDLE:
                    try:
                        await conn.close()
                    except (PoolClosed, psycopg.Error):
                        pass
            finally:
                try:
                    await entry.pool.putconn(conn)
                except (PoolClosed, psycopg.Error):
                    pass

    async def _discard(self, entry: _PoolEntry, conn: AsyncConnection[Any]) -> None:
        """Close a connection that was never issued and free its pool slot."""
        try:
            await conn.close()
        except psycopg.Error:
            pass
        finally:
            await self._return_lease(entry, conn, False)

    async def _return_lease(
        self, entry: _PoolEntry, conn: AsyncConnection[Any], issued: bool
    ) -> None:
        try:
            if issued:
                await self._release(entry, conn)
            else:
                try:
                    await entry.pool.putconn(conn)
                except (PoolClosed, psycopg.Error):
                    pass
        finally:
            if issued:
                async with self._lock:
                    entry.leases -= 1
                    if entry.retired and entry.leases == 0 and entry in self._retired:
                        self._retired.remove(entry)

    @asynccontextmanager
    async def lease(
        self,
        connection_id: int,
        load_row: LoadTargetRow,
        *,
        timeout_s: float,
    ) -> AsyncIterator[AsyncConnection[Any]]:
        """Lease a pool connection for at most caller-given bound (no FIFO layer)."""
        if timeout_s <= 0:
            raise TargetQueueTimeout
        deadline = monotonic() + timeout_s
        while True:
            entry, generation = await self._entry_for_attempt(
                connection_id, load_row, deadline
            )
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TargetQueueTimeout
            try:
                conn = await entry.pool.getconn(timeout=remaining)
            except PoolTimeout:
                async with self._lock:
                    failure_code = entry.failure_code
                    stale = (
                        entry.retired
                        or self._entries.get(connection_id) is not entry
                        or self._generations.get(connection_id, 0) != generation
                    )
                if failure_code is not None:
                    raise _error_for_failure(failure_code)
                if stale:
                    continue
                # A full pool and a still-pending physical connect both mean
                # the caller's lease budget expired before issuance.
                raise TargetQueueTimeout from None
            except PoolClosed:
                async with self._lock:
                    failure_code = entry.failure_code
                    stale = (
                        entry.retired
                        or self._entries.get(connection_id) is not entry
                        or self._generations.get(connection_id, 0) != generation
                    )
                    closed = self._closed
                if failure_code is not None:
                    raise _error_for_failure(failure_code)
                if stale:
                    continue
                if closed:
                    raise TargetInactive from None
                raise TargetQueueTimeout from None

            # psycopg_pool stamps _created_at right after connect and configure.
            if monotonic() - conn._created_at >= POOL_MAX_LIFETIME_S:
                await shield_cleanup(self._discard(entry, conn))
                continue

            issued = False
            try:
                async with self._lock:
                    retry = (
                        entry.retired
                        or self._entries.get(connection_id) is not entry
                        or self._generations.get(connection_id, 0) != generation
                    )
                    if not retry:
                        entry.leases += 1
                        issued = True
                if retry:
                    continue
                yield conn
            finally:
                await shield_cleanup(self._return_lease(entry, conn, issued))
            return

    async def close(self) -> None:
        """Stop all pools at app shutdown; checked-out connections close on return."""
        async with self._lock:
            self._closed = True
            entries = list(self._entries.values()) + list(self._retired)
            self._entries.clear()
            self._retired.clear()
            for entry in entries:
                entry.retired = True
                self._schedule_close_locked(entry)
            close_tasks = tuple(self._close_tasks)
        if close_tasks:
            await asyncio.gather(*close_tasks, return_exceptions=True)

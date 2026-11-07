"""S2c2 target runtime contract tests."""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from conftest import SENTINEL_SECRET_KEY
from pgutil import require_postgres, target_host_port, throwaway_database
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from sqlplus import targets
from sqlplus.loop import install_windows_selector_event_loop_policy
from sqlplus.secrets import Keyring, SecretsUnavailable, seal

install_windows_selector_event_loop_policy()

# Cover fresh physical connects under load; expected-timeout leases keep short budgets.
SUCCESS_LEASE_S = 10.0


@pytest.fixture
def keyring() -> Keyring:
    return Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)


def _pgpass_fields(line: str) -> list[str] | None:
    fields: list[str] = []
    value: list[str] = []
    escaped = False
    for char in line.rstrip("\r\n"):
        if escaped:
            value.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append("".join(value))
            value = []
        else:
            value.append(char)
    if escaped:
        value.append("\\")
    fields.append("".join(value))
    return fields if len(fields) == 5 else None


def _northwind_password() -> str:
    """Read the matching libpq pgpass entry without ever printing its value."""
    admin = require_postgres()
    params = conninfo_to_dict(admin)
    host = str(params.get("host") or "localhost")
    port = str(params.get("port") or "5432")
    configured = os.environ.get("PGPASSFILE")
    # libpq's default: %APPDATA%\postgresql\pgpass.conf on Windows, else ~/.pgpass.
    default = (
        Path(os.environ.get("APPDATA", "")) / "postgresql" / "pgpass.conf"
        if os.name == "nt"
        else Path.home() / ".pgpass"
    )
    path = Path(configured) if configured else default
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        pytest.fail("libpq password file cannot be read for northwind_ro")
    for line in lines:
        if not line or line.startswith("#"):
            continue
        fields = _pgpass_fields(line)
        if fields is None:
            continue
        entry_host, entry_port, database, user, password = fields
        if password and all(
            expected == "*" or expected == actual
            for expected, actual in (
                (entry_host, host),
                (entry_port, port),
                (database, "northwind"),
                (user, "northwind_ro"),
            )
        ):
            return password
    pytest.fail("pgpass has no nonempty northwind_ro entry for the admin host and port")


def _row(
    keyring: Keyring,
    password: str,
    *,
    row_id: int = 701,
    host: str | None = None,
    port: int | None = None,
    dbname: str = "northwind",
    username: str = "northwind_ro",
    max_concurrency: int = 2,
    is_active: bool = True,
) -> dict[str, object]:
    target_host, target_port = target_host_port()
    return {
        "id": row_id,
        "host": target_host if host is None else host,
        "port": target_port if port is None else port,
        "dbname": dbname,
        "username": username,
        "sslmode": "prefer",
        "secret_provider": "local_aead",
        "secret_payload": seal(
            keyring, "connection", row_id, "secret_payload", {"password": password}
        ),
        "max_concurrency": max_concurrency,
        "is_active": is_active,
    }


def _target_params(url: str) -> tuple[str, int, str]:
    params = conninfo_to_dict(url)
    return (
        str(params.get("host") or "localhost"),
        int(params.get("port") or 5432),
        str(params["dbname"]),
    )


def _quoted(identifier: str) -> sql.Identifier:
    return sql.Identifier(identifier)


async def _wait_for_pool_waiter(pool: object, queued_before: int) -> None:
    """Wait until a newly-created request is observably pending in the pool."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        stats = pool.get_stats()  # type: ignore[attr-defined]
        if stats.get("requests_waiting", 0) > 0:
            assert stats.get("requests_queued", 0) > queued_before
            return
        await asyncio.sleep(0.01)
    pytest.fail("target pool waiter was not queued")


def _load_committed(
    holder: dict[str, dict[str, object] | None],
) -> targets.LoadTargetRow:
    async def load_row() -> dict[str, object] | None:
        return holder["row"]

    return load_row


def _load_row(row: dict[str, object]) -> targets.LoadTargetRow:
    return _load_committed({"row": row})


async def _wait_until(predicate: Callable[[], bool], message: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    pytest.fail(message)


def _delayed_connection_class(
    factory: object, counter: targets.TargetConnectCounter, delay_s: float
) -> type[psycopg.AsyncConnection[object]]:
    """Test-only physical-connect delay through the connection-class seam."""
    base = factory(counter)  # type: ignore[operator]
    original_connect = base.connect

    class DelayedTargetConnection(base):
        @classmethod
        async def connect(
            cls, conninfo: str = "", **kwargs: object
        ) -> psycopg.AsyncConnection[object]:
            await asyncio.sleep(delay_s)
            return await original_connect(conninfo, **kwargs)

    return DelayedTargetConnection


@contextmanager
def _audit_roles(keyring: Keyring) -> Iterator[dict[str, dict[str, object]]]:
    admin_url = require_postgres()
    names = {
        "insert": "sqlplus_test_" + os.urandom(8).hex(),
        "temp": "sqlplus_test_" + os.urandom(8).hex(),
        "execute": "sqlplus_test_" + os.urandom(8).hex(),
        "control": "sqlplus_test_" + os.urandom(8).hex(),
        "hidden_table": "sqlplus_test_" + os.urandom(8).hex(),
        "hidden_function": "sqlplus_test_" + os.urandom(8).hex(),
    }
    passwords = {kind: "s2c2-" + os.urandom(16).hex() for kind in names}
    try:
        with throwaway_database(admin_url) as target_url:
            host, port, dbname = _target_params(target_url)
            with psycopg.connect(target_url) as conn:
                conn.execute(
                    sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                        _quoted(dbname)
                    )
                )
                conn.execute("CREATE SCHEMA audit_fixture")
                conn.execute("CREATE TABLE audit_fixture.items (id integer)")
                conn.execute(
                    "CREATE FUNCTION audit_fixture.extra_function() RETURNS integer "
                    "LANGUAGE sql AS 'SELECT 1'"
                )
                conn.execute(
                    "REVOKE ALL ON FUNCTION audit_fixture.extra_function() FROM PUBLIC"
                )
                for kind, name in names.items():
                    conn.execute(
                        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                            _quoted(name), sql.Literal(passwords[kind])
                        )
                    )
                    conn.execute(
                        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                            _quoted(dbname), _quoted(name)
                        )
                    )
                    if kind not in {"hidden_table", "hidden_function"}:
                        conn.execute(
                            sql.SQL("GRANT USAGE ON SCHEMA audit_fixture TO {}").format(
                                _quoted(name)
                            )
                        )
                    conn.execute(
                        sql.SQL("GRANT SELECT ON audit_fixture.items TO {}").format(
                            _quoted(name)
                        )
                    )
                conn.execute(
                    sql.SQL("GRANT INSERT ON audit_fixture.items TO {}").format(
                        _quoted(names["insert"])
                    )
                )
                conn.execute(
                    sql.SQL("GRANT TEMPORARY ON DATABASE {} TO {}").format(
                        _quoted(dbname), _quoted(names["temp"])
                    )
                )
                conn.execute(
                    sql.SQL(
                        "GRANT EXECUTE ON FUNCTION audit_fixture.extra_function() TO {}"
                    ).format(_quoted(names["execute"]))
                )
                conn.execute(
                    sql.SQL(
                        "GRANT EXECUTE ON FUNCTION audit_fixture.extra_function() TO {}"
                    ).format(_quoted(names["hidden_function"]))
                )
            rows = {
                kind: _row(
                    keyring,
                    passwords[kind],
                    row_id=810 + index,
                    host=host,
                    port=port,
                    dbname=dbname,
                    username=name,
                    max_concurrency=1,
                )
                for index, (kind, name) in enumerate(names.items())
            }
            yield rows
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            for name in names.values():
                conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(_quoted(name)))


def test_target_runtime_module_exists() -> None:
    assert targets.TARGET_TEST_AUDIT_TIMEOUT_S == 10.0


def test_secret_providers_fail_before_target_connect(
    keyring: Keyring,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    counter = targets.TargetConnectCounter()
    env_name = "SQLPLUS_TARGET_PASSWORD_S2C2_SENTINEL"
    row = _row(keyring, "unused", host="s2c2-host-sentinel.invalid")
    # A remote host passes the S12-TARGET-01 check only with verify-full.
    row["sslmode"] = "verify-full"
    row["secret_provider"] = "env"
    row["secret_payload"] = {"env_var": env_name}
    for value in (None, ""):
        if value is None:
            monkeypatch.delenv(env_name, raising=False)
        else:
            monkeypatch.setenv(env_name, value)
        with pytest.raises(SecretsUnavailable) as caught:
            asyncio.run(targets.connection_test(row, keyring, counter=counter))
        assert env_name not in str(caught.value)
    row["secret_provider"] = "local_aead"
    row["secret_payload"] = {
        "key_version": 1,
        "nonce": "bad",
        "ciphertext": "bad",
        "tag": "bad",
    }
    with pytest.raises(SecretsUnavailable):
        asyncio.run(targets.connection_test(row, keyring, counter=counter))
    assert counter.attempts == 0
    for sentinel in (env_name, "s2c2-host-sentinel.invalid"):
        assert sentinel not in caplog.text


def test_northwind_ro_connection_test_and_grant_audit(keyring: Keyring) -> None:
    password = _northwind_password()
    row = _row(keyring, password)
    frozen = datetime(2026, 9, 24, 12, 0, 0, 123456, tzinfo=UTC)

    async def run() -> tuple[dict[str, object], dict[str, object]]:
        return (
            await targets.connection_test(row, keyring),
            await targets.grant_audit(row, keyring, clock=lambda: frozen),
        )

    tested, audit = asyncio.run(run())
    assert tested["ok"] is True
    assert isinstance(tested["latency_ms"], int)
    assert isinstance(tested["server_version"], str)
    assert audit["checked_at"] == "2026-09-24T12:00:00.123456Z"
    assert audit["superuser"] is False
    assert audit["createdb"] is False
    assert audit["can_temp"] is False
    assert audit["schemas"] == [{"name": "public", "privileges": ["USAGE"]}]
    assert len(audit["tables"]) == 14
    assert all(entry["privileges"] == ["SELECT"] for entry in audit["tables"])
    assert audit["functions"] == []
    assert audit["write_capability_warning"] is False


def test_grant_audit_warns_for_effective_extra_grants(
    keyring: Keyring,
) -> None:
    with _audit_roles(keyring) as rows:
        audits = {
            kind: asyncio.run(targets.grant_audit(row, keyring))
            for kind, row in rows.items()
        }
    assert audits["insert"]["write_capability_warning"] is True
    assert any("INSERT" in entry["privileges"] for entry in audits["insert"]["tables"])
    assert audits["temp"]["can_temp"] is True
    assert audits["temp"]["write_capability_warning"] is True
    assert audits["execute"]["functions"]
    assert audits["execute"]["write_capability_warning"] is True
    assert audits["control"]["write_capability_warning"] is False
    assert not any(
        entry["name"] == "audit_fixture.items"
        for entry in audits["hidden_table"]["tables"]
    )
    assert audits["hidden_table"]["write_capability_warning"] is False
    assert audits["hidden_function"]["functions"] == []
    assert audits["hidden_function"]["write_capability_warning"] is False


def test_connection_failures_timeout_and_hardening(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    password = _northwind_password()
    counter = targets.TargetConnectCounter()
    wrong = _row(keyring, "s2c2-wrong-password-sentinel")
    monkeypatch.setenv("PGPASSWORD", password)
    with pytest.raises(targets.TargetConnectionFailed) as failed:
        asyncio.run(targets.connection_test(wrong, keyring, counter=counter))
    for sentinel in (
        "s2c2-wrong-password-sentinel",
        str(wrong["host"]),
        str(wrong["username"]),
        str(wrong["dbname"]),
    ):
        assert sentinel not in str(failed.value)
    attempts_after_wrong_password = counter.attempts

    empty = _row(keyring, "")
    with pytest.raises(SecretsUnavailable):
        asyncio.run(targets.connection_test(empty, keyring, counter=counter))
    assert counter.attempts == attempts_after_wrong_password

    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        closed_port = closed.getsockname()[1]
    refused = _row(keyring, password, host="127.0.0.1", port=closed_port)
    refusal_started = time.monotonic()
    with pytest.raises(targets.TargetConnectionFailed):
        asyncio.run(targets.connection_test(refused, keyring, timeout_s=8.0))
    assert time.monotonic() - refusal_started < 8.0

    localhost_refusal_started = time.monotonic()
    with pytest.raises(targets.TargetConnectionFailed):
        asyncio.run(
            targets.connection_test(
                {**refused, "host": "localhost"}, keyring, timeout_s=9.0
            )
        )
    assert time.monotonic() - localhost_refusal_started < 9.0

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    stop = threading.Event()

    def stall() -> None:
        try:
            connection, _ = listener.accept()
            try:
                stop.wait(5)
            finally:
                connection.close()
        finally:
            listener.close()

    thread = threading.Thread(target=stall)
    thread.start()
    started = time.monotonic()
    with pytest.raises(targets.TargetTimeout):
        asyncio.run(
            targets.connection_test(
                _row(keyring, password, host="127.0.0.1", port=port),
                keyring,
                timeout_s=3.0,
            )
        )
    elapsed = time.monotonic() - started
    stop.set()
    thread.join(timeout=6)
    assert 3.0 <= elapsed <= 8.0

    options_sentinel = "s2c2_pgoptions_sentinel"
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={options_sentinel}")

    async def search_path() -> str:
        conn = await targets.connect_target(_row(keyring, password), keyring)
        try:
            cursor = await conn.execute("SELECT current_setting('search_path')")
            value = await cursor.fetchone()
            assert value is not None
            return str(value[0])
        finally:
            await conn.close()

    assert options_sentinel not in asyncio.run(search_path())
    captured = caplog.text
    for sentinel in ("s2c2-wrong-password-sentinel", options_sentinel, "northwind_ro"):
        assert sentinel not in captured


def test_pool_is_lazy_bounded_retires_and_stops_failed_connects(
    keyring: Keyring,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password)
    counter = targets.TargetConnectCounter()

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring, counter=counter)
        assert counter.attempts == 0
        try:
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=SUCCESS_LEASE_S
            ) as first:
                await first.execute("SELECT 1")
                old_pool = registry._entries[int(row["id"])].pool
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=SUCCESS_LEASE_S
                ) as second:
                    await second.execute("SELECT 1")
                    with pytest.raises(targets.TargetQueueTimeout):
                        async with registry.lease(
                            int(row["id"]), _load_row(row), timeout_s=0.2
                        ):
                            pytest.fail("full pool issued a third lease")

                changed = {**row, "host": "127.0.0.1"}
                async with registry.lease(
                    int(changed["id"]), _load_row(changed), timeout_s=SUCCESS_LEASE_S
                ) as replacement:
                    assert registry._entries[int(row["id"])].pool is not old_pool
                    await replacement.execute("SELECT 1")
                assert old_pool.closed is True
            assert old_pool.closed is True

            failed = _row(keyring, "s2c2-pool-wrong-password", row_id=702)
            failure_started = time.monotonic()
            with pytest.raises(targets.TargetConnectionFailed):
                async with registry.lease(
                    int(failed["id"]), _load_row(failed), timeout_s=5.0
                ):
                    pytest.fail("bad target was leased")
            assert time.monotonic() - failure_started < 4.5
            after_failure = counter.attempts
            await asyncio.sleep(1.2)
            assert counter.attempts == after_failure

            with socket.socket() as closed:
                closed.bind(("127.0.0.1", 0))
                closed_port = closed.getsockname()[1]
            refused = _row(
                keyring,
                password,
                row_id=704,
                host="127.0.0.1",
                port=closed_port,
            )
            refusal_started = time.monotonic()
            with pytest.raises(targets.TargetConnectionFailed):
                async with registry.lease(
                    int(refused["id"]), _load_row(refused), timeout_s=8.0
                ):
                    pytest.fail("closed target was leased")
            assert time.monotonic() - refusal_started < 8.0
            assert int(refused["id"]) not in registry._entries

            env_name = "SQLPLUS_TARGET_PASSWORD_S2C2_POOL_SENTINEL"
            monkeypatch.delenv(env_name, raising=False)
            missing_env = {**row, "id": 706, "secret_provider": "env"}
            missing_env["secret_payload"] = {"env_var": env_name}
            before_missing_env = counter.attempts
            with pytest.raises(SecretsUnavailable):
                async with registry.lease(
                    int(missing_env["id"]), _load_row(missing_env), timeout_s=0.2
                ):
                    pytest.fail("missing env secret was leased")
            assert counter.attempts == before_missing_env
            for sentinel in ("s2c2-pool-wrong-password", env_name, "northwind_ro"):
                assert sentinel not in caplog.text

            invalidated = _row(keyring, password, row_id=705)
            async with registry.lease(
                int(invalidated["id"]),
                _load_row(invalidated),
                timeout_s=SUCCESS_LEASE_S,
            ) as held:
                invalidated_pool = registry._entries[int(invalidated["id"])].pool
                await registry.invalidate(int(invalidated["id"]))
                assert invalidated_pool.closed is True
                async with registry.lease(
                    int(invalidated["id"]),
                    _load_row(invalidated),
                    timeout_s=SUCCESS_LEASE_S,
                ) as replacement:
                    assert (
                        registry._entries[int(invalidated["id"])].pool
                        is not invalidated_pool
                    )
                    await replacement.execute("SELECT 1")
                await held.execute("SELECT 1")
            assert invalidated_pool.closed is True

            inactive = {**row, "id": 703, "is_active": False}
            before_inactive = counter.attempts
            with pytest.raises(targets.TargetInactive):
                async with registry.lease(
                    int(inactive["id"]), _load_row(inactive), timeout_s=0.2
                ):
                    pytest.fail("inactive target was leased")
            assert counter.attempts == before_inactive
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_invalidation_never_issues_a_waiter_from_a_retired_pool(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=720, max_concurrency=1)
    holder: dict[str, dict[str, object] | None] = {"row": row}
    load_row = _load_committed(holder)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            async with registry.lease(int(row["id"]), load_row, timeout_s=3.0) as held:
                old_pool = registry._entries[int(row["id"])].pool
                held_connection_id = id(held)
                queued_before = old_pool.get_stats().get("requests_queued", 0)

                async def waiting_connection_id() -> int:
                    async with registry.lease(
                        int(row["id"]), load_row, timeout_s=3.0
                    ) as waiting:
                        await waiting.execute("SELECT 1")
                        return id(waiting)

                waiter = asyncio.create_task(waiting_connection_id())
                await _wait_for_pool_waiter(old_pool, queued_before)
                holder["row"] = {**row, "host": "127.0.0.1"}
                await registry.invalidate(int(row["id"]))
                assert old_pool.closed is True
                await held.execute("SELECT 1")
            assert await waiter != held_connection_id
            assert old_pool.closed is True
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_waiter_reloads_committed_row_after_fingerprint_replacement(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=728, max_concurrency=1)
    holder: dict[str, dict[str, object] | None] = {"row": row}
    load_row = _load_committed(holder)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            async with registry.lease(int(row["id"]), load_row, timeout_s=3.0) as held:
                old_pool = registry._entries[int(row["id"])].pool
                queued_before = old_pool.get_stats().get("requests_queued", 0)

                async def waiting_fingerprint() -> str:
                    async with registry.lease(
                        int(row["id"]), load_row, timeout_s=3.0
                    ) as waiting:
                        await waiting.execute("SELECT 1")
                        return registry._entries[int(row["id"])].fingerprint

                waiter = asyncio.create_task(waiting_fingerprint())
                await _wait_for_pool_waiter(old_pool, queued_before)
                replacement = {**row, "host": "127.0.0.1"}
                holder["row"] = replacement
                async with registry.lease(
                    int(row["id"]), load_row, timeout_s=3.0
                ) as current:
                    await current.execute("SELECT 1")
                    assert (
                        registry._entries[int(row["id"])].fingerprint
                        == targets.TargetConnection.from_row(replacement).fingerprint()
                    )
                await held.execute("SELECT 1")

            assert (
                await waiter
                == targets.TargetConnection.from_row(replacement).fingerprint()
            )
            assert registry._entries[int(row["id"])].fingerprint == (
                targets.TargetConnection.from_row(replacement).fingerprint()
            )
            assert old_pool.closed is True
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_deactivation_wakes_confirmed_waiter_without_target_connect(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=731, max_concurrency=1)
    holder: dict[str, dict[str, object] | None] = {"row": row}
    load_row = _load_committed(holder)
    counter = targets.TargetConnectCounter()

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring, counter=counter)
        try:
            async with registry.lease(int(row["id"]), load_row, timeout_s=3.0) as held:
                pool = registry._entries[int(row["id"])].pool
                queued_before = pool.get_stats().get("requests_queued", 0)

                async def waiting_lease() -> None:
                    async with registry.lease(int(row["id"]), load_row, timeout_s=3.0):
                        pytest.fail("deactivated target was leased")

                waiter = asyncio.create_task(waiting_lease())
                await _wait_for_pool_waiter(pool, queued_before)
                holder["row"] = {**row, "is_active": False}
                attempts_before = counter.attempts
                await registry.invalidate(int(row["id"]))
                await held.execute("SELECT 1")
            with pytest.raises(targets.TargetInactive):
                await waiter
            assert counter.attempts == attempts_before
            assert int(row["id"]) not in registry._entries
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_stale_loaded_row_is_reloaded_after_generation_change(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    old = _row(keyring, password, row_id=732)
    replacement = {**old, "host": "127.0.0.1"}

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        loads = 0

        async def load_row() -> dict[str, object]:
            nonlocal loads
            loads += 1
            if loads == 1:
                await registry.invalidate(int(old["id"]))
                return old
            return replacement

        try:
            async with registry.lease(int(old["id"]), load_row, timeout_s=1.0) as conn:
                await conn.execute("SELECT 1")
                assert registry._entries[int(old["id"])].fingerprint == (
                    targets.TargetConnection.from_row(replacement).fingerprint()
                )
            assert loads >= 2
        finally:
            await registry.close()

    asyncio.run(run())


@pytest.mark.parametrize("load_error", [ValueError("x"), TimeoutError("x")])
def test_pool_loader_exceptions_propagate_unchanged(
    keyring: Keyring, load_error: BaseException
) -> None:
    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)

        async def load_row() -> None:
            raise load_error

        try:
            with pytest.raises(type(load_error)) as caught:
                async with registry.lease(735, load_row, timeout_s=1.0):
                    pytest.fail("failed loader was leased")
            assert caught.value is load_error
            assert registry.connect_counter.attempts == 0
        finally:
            await registry.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "body_error",
    [
        pytest.param(psycopg_pool_error, id=error_id)
        for error_id, psycopg_pool_error in (
            ("pool-timeout", targets.PoolTimeout("x")),
            ("pool-closed", targets.PoolClosed("x")),
            ("value-error", ValueError("x")),
            ("target-queue-timeout", targets.TargetQueueTimeout()),
        )
    ],
)
@pytest.mark.parametrize("invalidate_during_body", [False, True])
def test_pool_lease_body_preserves_the_original_exception(
    keyring: Keyring,
    body_error: BaseException,
    invalidate_during_body: bool,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=729)
    holder: dict[str, dict[str, object] | None] = {"row": row}
    load_row = _load_committed(holder)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            with pytest.raises(type(body_error)) as caught:
                async with registry.lease(
                    int(row["id"]), load_row, timeout_s=1.0
                ) as conn:
                    await conn.execute("SELECT 1")
                    if invalidate_during_body:
                        await registry.invalidate(int(row["id"]))
                    raise body_error
            assert caught.value is body_error
            assert registry._retired == []
            async with registry.lease(int(row["id"]), load_row, timeout_s=1.0) as conn:
                await conn.execute("SELECT 1")
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_refused_port_is_connection_without_background_retry(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        closed_port = closed.getsockname()[1]
    row = _row(keyring, password, row_id=730, host="127.0.0.1", port=closed_port)
    holder: dict[str, dict[str, object] | None] = {"row": row}
    counter = targets.TargetConnectCounter()

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring, counter=counter)
        try:
            started = time.monotonic()
            with pytest.raises(targets.TargetConnectionFailed):
                async with registry.lease(
                    int(row["id"]), _load_committed(holder), timeout_s=8.0
                ):
                    pytest.fail("refused target was leased")
            assert time.monotonic() - started < 8.0
            assert counter.attempts == 1
            await asyncio.sleep(1.2)
            assert counter.attempts == 1
            assert int(row["id"]) not in registry._entries
        finally:
            await registry.close()

    asyncio.run(run())


def test_lazy_pool_grows_only_for_waiting_leases(keyring: Keyring) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=733, max_concurrency=4)

    async def run() -> None:
        one_counter = targets.TargetConnectCounter()
        one_registry = targets.TargetPoolRegistry(keyring, counter=one_counter)
        try:
            async with one_registry.lease(
                int(row["id"]), _load_row(row), timeout_s=1.0
            ) as conn:
                await conn.execute("SELECT 1")
            pool = one_registry._entries[int(row["id"])].pool
            await asyncio.sleep(1.5)
            assert one_counter.attempts == 1
            assert pool.get_stats()["pool_size"] == 1
        finally:
            await one_registry.close()

        concurrent_counter = targets.TargetConnectCounter()
        concurrent_registry = targets.TargetPoolRegistry(
            keyring, counter=concurrent_counter
        )
        release = asyncio.Event()
        entered = 0

        async def held_lease() -> None:
            nonlocal entered
            async with concurrent_registry.lease(
                int(row["id"]), _load_row(row), timeout_s=2.0
            ) as conn:
                await conn.execute("SELECT 1")
                entered += 1
                await release.wait()

        try:
            workers = [asyncio.create_task(held_lease()) for _ in range(3)]
            await _wait_until(lambda: entered == 3, "concurrent leases were not issued")
            assert concurrent_counter.attempts <= 3
            release.set()
            await asyncio.gather(*workers)
        finally:
            release.set()
            await concurrent_registry.close()

    asyncio.run(run())


def test_registry_close_awaits_failed_pool_close_task(
    keyring: Keyring, caplog: pytest.LogCaptureFixture
) -> None:
    row = _row(keyring, "s2c2-close-task-password", row_id=734)
    caplog.set_level(logging.ERROR, logger="asyncio")

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        with pytest.raises(targets.TargetConnectionFailed):
            async with registry.lease(int(row["id"]), _load_row(row), timeout_s=5.0):
                pytest.fail("failed target was leased")
        await registry.close()
        assert registry._close_tasks == set()

    asyncio.run(run())
    gc.collect()
    assert "Task was destroyed but it is pending" not in caplog.text
    assert "exception was never retrieved" not in caplog.text


def test_pool_fingerprint_recreates_pool_for_each_concurrency_limit(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=721, max_concurrency=2)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=1.0
            ) as held:
                first_pool = registry._entries[int(row["id"])].pool
                lowered = {**row, "max_concurrency": 1}
                async with registry.lease(
                    int(lowered["id"]), _load_row(lowered), timeout_s=1.0
                ) as lower:
                    lower_pool = registry._entries[int(row["id"])].pool
                    await lower.execute("SELECT 1")
                    assert lower_pool is not first_pool
                    assert lower_pool.max_size == 1
                await held.execute("SELECT 1")
            raised = {**row, "max_concurrency": 3}
            async with registry.lease(
                int(raised["id"]), _load_row(raised), timeout_s=1.0
            ) as higher:
                higher_pool = registry._entries[int(row["id"])].pool
                await higher.execute("SELECT 1")
                assert higher_pool.max_size == 3
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_failed_connect_stores_only_a_safe_failure_code(
    keyring: Keyring,
) -> None:
    row = _row(keyring, "s2c2-traceback-password-sentinel", row_id=722)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            with pytest.raises(targets.TargetConnectionFailed) as caught:
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=5.0
                ):
                    pytest.fail("wrong password was leased")
            assert caught.value.__context__ is None
            assert caught.value.__cause__ is None
            assert registry._retired == []
            assert all(
                not isinstance(value, BaseException)
                for entry in registry._entries.values()
                for value in vars(entry).values()
            )
        finally:
            await registry.close()

    asyncio.run(run())


def test_idle_pool_invalidation_does_not_accumulate_retired_entries(
    keyring: Keyring,
) -> None:
    password = _northwind_password()

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            for row_id in range(723, 726):
                row = _row(keyring, password, row_id=row_id)
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=1.0
                ) as conn:
                    await conn.execute("SELECT 1")
                pool = registry._entries[row_id].pool
                await registry.invalidate(row_id)
                assert pool.closed is True
                assert registry._retired == []
        finally:
            await registry.close()

    asyncio.run(run())


def test_slow_successful_pool_connect_expires_lease_as_queue_timeout(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=726)
    original_factory = targets._counted_connection_class

    def delayed_factory(
        counter: targets.TargetConnectCounter,
    ) -> type[psycopg.AsyncConnection[object]]:
        return _delayed_connection_class(original_factory, counter, 0.3)

    monkeypatch.setattr(targets, "_counted_connection_class", delayed_factory)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            with pytest.raises(targets.TargetQueueTimeout):
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=0.1
                ):
                    pytest.fail("slow physical connect issued a lease")
            entry = registry._entries[int(row["id"])]
            assert entry.retired is False
            await asyncio.sleep(0.4)
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=1.0
            ) as conn:
                await conn.execute("SELECT 1")
            assert registry._entries[int(row["id"])] is entry
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_physical_connect_deadline_is_target_timeout(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    password = _northwind_password()
    monkeypatch.setattr(targets, "POOL_CONNECT_TIMEOUT_S", 3)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    stop = threading.Event()

    def stall() -> None:
        try:
            connection, _ = listener.accept()
            try:
                stop.wait(5)
            finally:
                connection.close()
        finally:
            listener.close()

    thread = threading.Thread(target=stall)
    thread.start()

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            with pytest.raises(targets.TargetTimeout):
                row = _row(keyring, password, row_id=727, host="127.0.0.1", port=port)
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=5.0
                ):
                    pytest.fail("stalled target was leased")
        finally:
            await registry.close()

    started = time.monotonic()
    asyncio.run(run())
    elapsed = time.monotonic() - started
    stop.set()
    thread.join(timeout=6)
    assert 3.0 <= elapsed <= 8.0


def test_pool_two_replacements_do_not_restore_a_stale_fingerprint(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    first = _row(keyring, password, row_id=736, max_concurrency=1)
    second = {**first, "host": "127.0.0.1", "max_concurrency": 2}
    third = {**first, "max_concurrency": 3}
    holder: dict[str, dict[str, object] | None] = {"row": first}
    second_load_started = asyncio.Event()
    release_second_load = asyncio.Event()
    waiter_loads = 0

    async def delayed_loader() -> dict[str, object] | None:
        nonlocal waiter_loads
        waiter_loads += 1
        snapshot = holder["row"]
        if waiter_loads == 2:
            second_load_started.set()
            await release_second_load.wait()
        return snapshot

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            async with registry.lease(
                int(first["id"]), _load_committed(holder), timeout_s=3.0
            ) as held:
                old_pool = registry._entries[int(first["id"])].pool
                queued_before = old_pool.get_stats().get("requests_queued", 0)

                async def wait_for_lease() -> None:
                    async with registry.lease(
                        int(first["id"]), delayed_loader, timeout_s=3.0
                    ) as conn:
                        await conn.execute("SELECT 1")

                waiter = asyncio.create_task(wait_for_lease())
                await _wait_for_pool_waiter(old_pool, queued_before)

                holder["row"] = second
                async with registry.lease(
                    int(first["id"]), _load_committed(holder), timeout_s=3.0
                ) as conn:
                    await conn.execute("SELECT 1")
                await second_load_started.wait()

                holder["row"] = third
                async with registry.lease(
                    int(first["id"]), _load_committed(holder), timeout_s=3.0
                ) as conn:
                    await conn.execute("SELECT 1")
                release_second_load.set()
                await held.execute("SELECT 1")

            await waiter
            live = registry._entries[int(first["id"])]
            assert (
                live.fingerprint
                == targets.TargetConnection.from_row(third).fingerprint()
            )
            assert live.pool.max_size == 3
        finally:
            release_second_load.set()
            await registry.close()

    asyncio.run(run())


def test_pool_stale_active_load_after_inactive_retirement_never_connects(
    keyring: Keyring,
) -> None:
    password = _northwind_password()
    active = _row(keyring, password, row_id=737, max_concurrency=1)
    holder: dict[str, dict[str, object] | None] = {"row": active}
    first_load_started = asyncio.Event()
    release_first_load = asyncio.Event()
    gated_loads = 0
    counter = targets.TargetConnectCounter()

    async def stale_active_loader() -> dict[str, object] | None:
        nonlocal gated_loads
        gated_loads += 1
        snapshot = holder["row"]
        if gated_loads == 1:
            first_load_started.set()
            await release_first_load.wait()
        return snapshot

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring, counter=counter)
        try:
            async with registry.lease(
                int(active["id"]), _load_committed(holder), timeout_s=3.0
            ) as conn:
                await conn.execute("SELECT 1")
            attempts_after_active_lease = counter.attempts

            async def stale_lease() -> None:
                async with registry.lease(
                    int(active["id"]), stale_active_loader, timeout_s=3.0
                ):
                    pytest.fail("stale active row was leased")

            waiting = asyncio.create_task(stale_lease())
            await first_load_started.wait()
            holder["row"] = {**active, "is_active": False}
            with pytest.raises(targets.TargetInactive):
                async with registry.lease(
                    int(active["id"]), _load_committed(holder), timeout_s=3.0
                ):
                    pytest.fail("inactive row was leased")
            release_first_load.set()
            with pytest.raises(targets.TargetInactive):
                await waiting
            assert gated_loads == 2
            assert int(active["id"]) not in registry._entries
            assert counter.attempts == attempts_after_active_lease
        finally:
            release_first_load.set()
            await registry.close()

    asyncio.run(run())


def test_pool_broken_connection_returns_its_only_slot(keyring: Keyring) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=738, max_concurrency=1)
    body_error: psycopg.OperationalError | None = None

    async def run() -> None:
        nonlocal body_error
        registry = targets.TargetPoolRegistry(keyring)
        try:
            with pytest.raises(psycopg.OperationalError) as caught:
                async with registry.lease(
                    int(row["id"]), _load_row(row), timeout_s=3.0
                ) as conn:
                    await conn.execute("SET idle_session_timeout = '100ms'")
                    await conn.commit()
                    await asyncio.sleep(0.5)
                    try:
                        await conn.execute("SELECT 1")
                    except psycopg.OperationalError as error:
                        body_error = error
                        raise
            assert caught.value is body_error
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=3.0
            ) as conn:
                await conn.execute("SELECT 1")
        finally:
            await registry.close()

    asyncio.run(run())


def test_pool_failing_rollback_returns_the_connection(keyring: Keyring) -> None:
    password = _northwind_password()
    row = _row(keyring, password, row_id=739, max_concurrency=1)

    async def run() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        returned: list[object] = []
        try:
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=3.0
            ) as conn:
                pool = registry._entries[int(row["id"])].pool
                original_putconn = pool.putconn

                async def traced_putconn(returned_conn: object) -> None:
                    returned.append(returned_conn)
                    await original_putconn(returned_conn)  # type: ignore[arg-type]

                pool.putconn = traced_putconn  # type: ignore[method-assign]

                async def failing_rollback() -> None:
                    raise psycopg.OperationalError("test rollback failure")

                conn.rollback = failing_rollback  # type: ignore[method-assign]
                await conn.execute("SELECT 1")

            assert returned == [conn]
            async with registry.lease(
                int(row["id"]), _load_row(row), timeout_s=3.0
            ) as next_conn:
                await next_conn.execute("SELECT 1")
        finally:
            await registry.close()

    asyncio.run(run())

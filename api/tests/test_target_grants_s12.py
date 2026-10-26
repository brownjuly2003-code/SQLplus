"""S12-TARGET-03: the grant audit snapshot, target sessions and pool reuse."""

from __future__ import annotations

import asyncio
import secrets
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from conftest import SENTINEL_SECRET_KEY
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from psycopg import sql

from sqlplus import targets
from sqlplus.app import create_app
from sqlplus.passwords import Passwords
from sqlplus.routes.run import _load_target_row
from sqlplus.secrets import Keyring, seal

BASE_URL = "https://testserver"
ADMIN_LOGIN = "s12-t03-admin"
ADMIN_PASSWORD = "s12-t03-admin-password"
_IDENTITY_SQL = (
    "SELECT pg_backend_pid(), current_user, current_database(), count(*) FROM probe"
)
_SNAPSHOT: dict[str, object] = {
    "checked_at": "2026-10-24T00:00:00.000000Z",
    "server_version": "16.0",
    "current_user": "reader",
    "superuser": False,
    "createdb": False,
    "can_temp": False,
    "write_capability_warning": False,
    "schemas": [],
    "tables": [],
    "functions": [],
}


@pytest.fixture
def target() -> Iterator[dict[str, Any]]:
    """Two disposable databases and two roles with one password.

    Both roles may connect to both databases and read `probe`, so a PATCH of
    username or dbname still reaches the target.
    """
    admin_url = require_postgres()
    host, port = target_host_port()
    roles = ["sqlplus_t03_" + secrets.token_hex(6) for _ in range(2)]
    password = "t03-" + secrets.token_hex(16)
    try:
        with psycopg.connect(admin_url, autocommit=True) as cluster:
            for role in roles:
                cluster.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
        with (
            throwaway_database(admin_url) as first,
            throwaway_database(admin_url) as second,
        ):
            dbnames: list[str] = []
            for url in (first, second):
                with psycopg.connect(url, autocommit=True) as conn:
                    dbname = conn.info.dbname
                    dbnames.append(dbname)
                    database = sql.Identifier(dbname)
                    conn.execute(
                        sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(
                            database
                        )
                    )
                    conn.execute("CREATE TABLE probe (id integer)")
                    conn.execute("INSERT INTO probe VALUES (1)")
                    for role in roles:
                        conn.execute(
                            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                                database, sql.Identifier(role)
                            )
                        )
                        conn.execute(
                            sql.SQL("GRANT SELECT ON probe TO {}").format(
                                sql.Identifier(role)
                            )
                        )
            yield {
                "admin_url": admin_url,
                "url": first,
                "host": host,
                "port": port,
                "dbnames": dbnames,
                "roles": roles,
                "password": password,
            }
    finally:
        with psycopg.connect(admin_url, autocommit=True) as cluster:
            for role in roles:
                cluster.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE usename = %s",
                    (role,),
                )
                cluster.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


@pytest.fixture
def app(db_url: str) -> FastAPI:
    application = create_app()
    application.state.passwords = Passwords()
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as value:
        yield value


def _admin_headers(db_url: str, client: TestClient) -> dict[str, str]:
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, 'admin', %s)",
            (ADMIN_LOGIN, ADMIN_LOGIN, Passwords().hash(ADMIN_PASSWORD)),
        )
    response = client.post(
        "/api/v1/auth/login", json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": str(response.json()["csrf_token"])}


def _stub_target(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connection_test(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        return {"ok": True, "latency_ms": 1, "server_version": "16.0"}

    async def grant_audit(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        return dict(_SNAPSHOT)

    monkeypatch.setattr("sqlplus.targets.connection_test", connection_test)
    monkeypatch.setattr("sqlplus.targets.grant_audit", grant_audit)


def _backend_alive(admin_url: str, pid: int) -> bool:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        found = conn.execute(
            "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (pid,)
        ).fetchone()
    return found is not None


def _backend_gone(admin_url: str, pid: int) -> bool:
    """Wait for a closed client's backend to exit; False if it stays."""
    deadline = time.monotonic() + 5.0
    while _backend_alive(admin_url, pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _execute(url: str, statement: sql.Composable) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(statement)


def _terminate(admin_url: str, pid: int) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
    assert _backend_gone(admin_url, pid)


# ---------------------------------------------------------------------------
# The stored audit is a snapshot of one connect configuration.


# S12-TARGET-06: a new host or port takes the secret in the same PATCH.
_SAME_SECRET: dict[str, object] = {
    "secret_provider": "local_aead",
    "secret": {"password": "s12-t03-first"},
}
_CLEARING_PATCHES: dict[str, dict[str, object]] = {
    "host": {"host": "localhost", **_SAME_SECRET},
    "port": {"port": 5433, **_SAME_SECRET},
    "dbname": {"dbname": "warehouse_2"},
    "username": {"username": "reader_2"},
    "sslmode": {"sslmode": "disable"},
    "new local secret": {
        "secret_provider": "local_aead",
        "secret": {"password": "s12-t03-second"},
    },
    "same local secret": _SAME_SECRET,
    "env secret": {
        "secret_provider": "env",
        "secret": {"env_var": "SQLPLUS_TARGET_PASSWORD_S12_T03"},
    },
}
_KEEPING_PATCHES: dict[str, dict[str, object]] = {
    "name": {"name": "s12-t03-renamed"},
    "max_concurrency": {"max_concurrency": 3},
    "is_active": {"is_active": False},
    "default_budget": {"default_budget": {"row_cap": 2}},
    "same host": {"host": "127.0.0.1"},
    "same port": {"port": 5432},
    "same dbname": {"dbname": "warehouse"},
    "same username": {"username": "reader"},
    "same sslmode": {"sslmode": "prefer"},
}


def test_patch_clears_the_audit_exactly_when_the_connect_configuration_changes(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_target(monkeypatch)
    headers = _admin_headers(db_url, client)
    cases = [(name, body, {}) for name, body in _CLEARING_PATCHES.items()]
    cases += [(name, body, _SNAPSHOT) for name, body in _KEEPING_PATCHES.items()]
    for index, (case, body, expected) in enumerate(cases):
        created = client.post(
            "/api/v1/admin/connections",
            json={
                "name": f"s12-t03-{index}",
                "host": "127.0.0.1",
                "port": 5432,
                "dbname": "warehouse",
                "username": "reader",
                "sslmode": "prefer",
                "secret_provider": "local_aead",
                "secret": {"password": "s12-t03-first"},
                "max_concurrency": 2,
                "default_budget": {"row_cap": 1},
            },
            headers=headers,
        )
        assert created.status_code == 201, (case, created.text)
        assert created.json()["grant_audit"] == _SNAPSHOT, case
        connection_id = created.json()["connection_id"]
        patched = client.patch(
            f"/api/v1/admin/connections/{connection_id}", json=body, headers=headers
        )
        assert patched.status_code == 200, (case, patched.text)
        assert patched.json()["grant_audit"] == expected, case
        stored = client.get(f"/api/v1/admin/connections/{connection_id}")
        assert stored.status_code == 200, (case, stored.text)
        assert stored.json()["grant_audit"] == expected, case


def test_fingerprint_covers_every_connect_field_and_nothing_else() -> None:
    base: dict[str, object] = {
        "id": 1,
        "host": "127.0.0.1",
        "port": 5432,
        "dbname": "warehouse",
        "username": "reader",
        "sslmode": "prefer",
        "secret_provider": "local_aead",
        "secret_payload": {"v": 1, "ct": "first"},
        "max_concurrency": 2,
        "is_active": True,
    }
    reference = targets.TargetConnection.from_row(base).fingerprint()
    for field, value in {
        "host": "localhost",
        "port": 5433,
        "dbname": "warehouse_2",
        "username": "reader_2",
        "sslmode": "disable",
        "secret_provider": "env",
        "secret_payload": {"v": 1, "ct": "second"},
        "max_concurrency": 3,
    }.items():
        changed = targets.TargetConnection.from_row(base | {field: value})
        assert changed.fingerprint() != reference, field
    for field, value in {"id": 2, "is_active": False}.items():
        same = targets.TargetConnection.from_row(base | {field: value})
        assert same.fingerprint() == reference, field


# ---------------------------------------------------------------------------
# A PATCH or deactivation reaches every API process through the committed row.


def _create_target_connection(
    client: TestClient, headers: dict[str, str], target: dict[str, Any]
) -> int:
    created = client.post(
        "/api/v1/admin/connections",
        json={
            "name": "s12-t03-" + secrets.token_hex(3),
            "host": target["host"],
            "port": target["port"],
            "dbname": target["dbnames"][0],
            "username": target["roles"][0],
            "sslmode": "prefer",
            "secret_provider": "local_aead",
            "secret": {"password": target["password"]},
            "max_concurrency": 2,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["grant_audit"]["current_user"] == target["roles"][0]
    return int(created.json()["connection_id"])


async def _second_process(
    app: FastAPI, counter: targets.TargetConnectCounter
) -> targets.TargetPoolRegistry:
    """The registry of another API process, which never sees invalidate()."""
    settings = app.state.settings
    return targets.TargetPoolRegistry(
        Keyring.from_settings(settings),
        counter=counter,
        sslrootcert=settings.target_sslrootcert,
    )


async def _lease_identity(
    app: FastAPI, registry: targets.TargetPoolRegistry, connection_id: int
) -> tuple[int, str, str]:
    request = SimpleNamespace(app=app)

    async def load_row() -> dict[str, object] | None:
        # The committed-row reader that runs and previews pass to lease().
        return await _load_target_row(request, connection_id)

    async with registry.lease(connection_id, load_row, timeout_s=5.0) as conn:
        cursor = await conn.execute(_IDENTITY_SQL)
        found = await cursor.fetchone()
    assert found is not None and found[3] == 1
    return int(found[0]), str(found[1]), str(found[2])


def _patch_bodies(target: dict[str, Any]) -> dict[str, dict[str, object]]:
    other_host = "localhost" if target["host"] == "127.0.0.1" else "127.0.0.1"
    return {
        "username": {"username": target["roles"][1]},
        "dbname": {"dbname": target["dbnames"][1]},
        "host": {
            "host": other_host,
            "secret_provider": "local_aead",
            "secret": {"password": target["password"]},
        },
        "sslmode": {"sslmode": "disable"},
        "secret": {
            "secret_provider": "local_aead",
            "secret": {"password": target["password"]},
        },
        "max_concurrency": {"max_concurrency": 3},
    }


@pytest.mark.parametrize(
    "change", ["username", "dbname", "host", "sslmode", "secret", "max_concurrency"]
)
def test_patch_retires_old_sessions_in_every_api_process(
    target: dict[str, Any], db_url: str, client: TestClient, change: str
) -> None:
    headers = _admin_headers(db_url, client)
    connection_id = _create_target_connection(client, headers, target)
    app = client.app
    assert isinstance(app, FastAPI)
    here = app.state.target_pools
    other = client.portal.call(_second_process, app, targets.TargetConnectCounter())
    admin_url = target["admin_url"]
    try:
        here_old = client.portal.call(_lease_identity, app, here, connection_id)
        other_old = client.portal.call(_lease_identity, app, other, connection_id)
        assert here_old[0] != other_old[0]

        patched = client.patch(
            f"/api/v1/admin/connections/{connection_id}",
            json=_patch_bodies(target)[change],
            headers=headers,
        )
        assert patched.status_code == 200, patched.text
        if change == "max_concurrency":
            assert patched.json()["grant_audit"]["current_user"] == target["roles"][0]
        else:
            assert patched.json()["grant_audit"] == {}
        # The PATCH process closed its idle session before answering.
        assert _backend_gone(admin_url, here_old[0])
        # Another process learns of the change from its next committed read.
        assert _backend_alive(admin_url, other_old[0])

        other_new = client.portal.call(_lease_identity, app, other, connection_id)
        here_new = client.portal.call(_lease_identity, app, here, connection_id)
        assert other_new[0] != other_old[0]
        assert here_new[0] != here_old[0]
        assert _backend_gone(admin_url, other_old[0])
        user = target["roles"][1] if change == "username" else target["roles"][0]
        dbname = target["dbnames"][1] if change == "dbname" else target["dbnames"][0]
        assert other_new[1:] == here_new[1:] == (user, dbname)
    finally:
        client.portal.call(other.close)


def test_metadata_patch_keeps_the_session_of_an_unchanged_configuration(
    target: dict[str, Any], db_url: str, client: TestClient
) -> None:
    """Control: another process retires only on a changed fingerprint."""
    headers = _admin_headers(db_url, client)
    connection_id = _create_target_connection(client, headers, target)
    app = client.app
    assert isinstance(app, FastAPI)
    here = app.state.target_pools
    other = client.portal.call(_second_process, app, targets.TargetConnectCounter())
    try:
        here_old = client.portal.call(_lease_identity, app, here, connection_id)
        other_old = client.portal.call(_lease_identity, app, other, connection_id)
        renamed = client.patch(
            f"/api/v1/admin/connections/{connection_id}",
            json={"name": "s12-t03-renamed", "default_budget": {"row_cap": 2}},
            headers=headers,
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["grant_audit"]["current_user"] == target["roles"][0]
        assert _backend_gone(target["admin_url"], here_old[0])
        assert client.portal.call(_lease_identity, app, other, connection_id) == (
            other_old
        )
        here_new = client.portal.call(_lease_identity, app, here, connection_id)
        assert here_new[0] != here_old[0]
    finally:
        client.portal.call(other.close)


def test_deactivation_refuses_new_leases_everywhere_and_ends_sessions(
    target: dict[str, Any], db_url: str, client: TestClient
) -> None:
    headers = _admin_headers(db_url, client)
    connection_id = _create_target_connection(client, headers, target)
    app = client.app
    assert isinstance(app, FastAPI)
    here = app.state.target_pools
    other_counter = targets.TargetConnectCounter()
    other = client.portal.call(_second_process, app, other_counter)
    admin_url = target["admin_url"]
    held = threading.Event()
    release = threading.Event()
    seen: dict[str, int] = {}

    async def hold_a_run() -> None:
        request = SimpleNamespace(app=app)

        async def load_row() -> dict[str, object] | None:
            return await _load_target_row(request, connection_id)

        async with here.lease(connection_id, load_row, timeout_s=5.0) as conn:
            cursor = await conn.execute("SELECT pg_backend_pid()")
            found = await cursor.fetchone()
            assert found is not None
            seen["pid"] = int(found[0])
            held.set()
            await asyncio.to_thread(release.wait, 10)
            cursor = await conn.execute("SELECT count(*) FROM probe")
            found = await cursor.fetchone()
            assert found is not None
            seen["rows"] = int(found[0])

    try:
        other_old = client.portal.call(_lease_identity, app, other, connection_id)
        running = client.portal.start_task_soon(hold_a_run)
        try:
            assert held.wait(10)
            deactivated = client.patch(
                f"/api/v1/admin/connections/{connection_id}",
                json={"is_active": False},
                headers=headers,
            )
            assert deactivated.status_code == 200, deactivated.text
            here_attempts = here.connect_counter.attempts
            other_attempts = other_counter.attempts
            for registry in (here, other):
                with pytest.raises(targets.TargetInactive):
                    client.portal.call(_lease_identity, app, registry, connection_id)
            assert here.connect_counter.attempts == here_attempts
            assert other_counter.attempts == other_attempts
            assert _backend_gone(admin_url, other_old[0])
            # A run admitted before the commit finishes on its session.
            assert _backend_alive(admin_url, seen["pid"])
        finally:
            release.set()
            running.result(timeout=10)
        assert seen["rows"] == 1
        assert _backend_gone(admin_url, seen["pid"])
    finally:
        client.portal.call(other.close)


# ---------------------------------------------------------------------------
# A target-side change: object privileges act at once, a login only reaches new
# sessions, so no lease is issued on a session older than the lifetime bound.


def _row(target: dict[str, Any], keyring: Keyring) -> dict[str, object]:
    return {
        "id": 1303,
        "host": target["host"],
        "port": target["port"],
        "dbname": target["dbnames"][0],
        "username": target["roles"][0],
        "sslmode": "disable",
        "secret_provider": "local_aead",
        "secret_payload": seal(
            keyring,
            "connection",
            1303,
            "secret_payload",
            {"password": target["password"]},
        ),
        "max_concurrency": 1,
        "is_active": True,
    }


def _registry_run(target: dict[str, Any], steps: Any) -> None:
    keyring = Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)
    row = _row(target, keyring)

    async def lease_pid(registry: targets.TargetPoolRegistry) -> int:
        async def load_row() -> dict[str, object]:
            return row

        async with registry.lease(int(row["id"]), load_row, timeout_s=5.0) as conn:
            cursor = await conn.execute(_IDENTITY_SQL)
            found = await cursor.fetchone()
        assert found is not None and found[3] == 1
        return int(found[0])

    async def main() -> None:
        registry = targets.TargetPoolRegistry(keyring)
        try:
            await steps(registry, row, lease_pid)
        finally:
            await registry.close()

    asyncio.run(main())


def test_object_revocation_reaches_the_next_statement_of_a_pooled_session(
    target: dict[str, Any],
) -> None:
    role = sql.Identifier(target["roles"][0])

    async def steps(registry: Any, row: dict[str, object], lease_pid: Any) -> None:
        pid = await lease_pid(registry)
        await asyncio.to_thread(
            _execute,
            target["url"],
            sql.SQL("REVOKE SELECT ON probe FROM {}").format(role),
        )

        async def load_row() -> dict[str, object]:
            return row

        async with registry.lease(int(row["id"]), load_row, timeout_s=5.0) as conn:
            cursor = await conn.execute("SELECT pg_backend_pid()")
            found = await cursor.fetchone()
            assert found is not None and found[0] == pid
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await conn.execute("SELECT count(*) FROM probe")
        await asyncio.to_thread(
            _execute,
            target["url"],
            sql.SQL("GRANT SELECT ON probe TO {}").format(role),
        )
        assert await lease_pid(registry) == pid

    _registry_run(target, steps)


def test_no_lease_is_issued_on_a_session_older_than_the_lifetime(
    target: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(targets, "POOL_MAX_LIFETIME_S", 1.0, raising=False)
    admin_url = target["admin_url"]

    async def steps(registry: Any, _row: dict[str, object], lease_pid: Any) -> None:
        first = await lease_pid(registry)
        assert await lease_pid(registry) == first
        await asyncio.sleep(1.2)
        second = await lease_pid(registry)
        assert second != first
        assert await asyncio.to_thread(_backend_gone, admin_url, first)
        assert await lease_pid(registry) == second

    _registry_run(target, steps)


@pytest.mark.parametrize(
    "revocation",
    [
        "ALTER ROLE {role} NOLOGIN",
        "REVOKE CONNECT ON DATABASE {dbname} FROM {role}",
    ],
)
def test_login_revocation_reaches_the_first_lease_after_the_lifetime(
    target: dict[str, Any], monkeypatch: pytest.MonkeyPatch, revocation: str
) -> None:
    monkeypatch.setattr(targets, "POOL_MAX_LIFETIME_S", 1.5, raising=False)
    admin_url = target["admin_url"]
    statement = sql.SQL(revocation).format(
        role=sql.Identifier(target["roles"][0]),
        dbname=sql.Identifier(target["dbnames"][0]),
    )

    async def steps(registry: Any, _row: dict[str, object], lease_pid: Any) -> None:
        first = await lease_pid(registry)
        await asyncio.to_thread(_execute, target["url"], statement)
        # PostgreSQL does not end a session authenticated before the change.
        assert await lease_pid(registry) == first
        await asyncio.sleep(1.7)
        with pytest.raises(targets.TargetConnectionFailed):
            await lease_pid(registry)
        assert await asyncio.to_thread(_backend_gone, admin_url, first)

    _registry_run(target, steps)


def test_terminated_sessions_of_a_revoked_login_serve_no_lease(
    target: dict[str, Any],
) -> None:
    admin_url = target["admin_url"]
    role = sql.Identifier(target["roles"][0])

    async def steps(registry: Any, _row: dict[str, object], lease_pid: Any) -> None:
        first = await lease_pid(registry)
        await asyncio.to_thread(
            _execute, target["url"], sql.SQL("ALTER ROLE {} NOLOGIN").format(role)
        )
        await asyncio.to_thread(_terminate, admin_url, first)
        with pytest.raises((psycopg.OperationalError, targets.TargetConnectionFailed)):
            await lease_pid(registry)
        with pytest.raises(targets.TargetConnectionFailed):
            await lease_pid(registry)

    _registry_run(target, steps)

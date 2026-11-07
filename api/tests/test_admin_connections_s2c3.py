"""S2c3 admin connection API contracts."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from sqlplus import cursors, targets
from sqlplus.app import create_app
from sqlplus.cli import main as cli_main
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.passwords import Passwords
from sqlplus.routes.admin import (
    CONNECTION_BUDGET_CEILINGS,
    ConnectionWrite,
    PatchConnectionRequest,
)

BASE_URL = "https://testserver"
PASSWORD = "s2c3-admin-password"
_TARGET_COLUMNS = (
    "id",
    "host",
    "port",
    "dbname",
    "username",
    "sslmode",
    "secret_provider",
    "secret_payload",
    "max_concurrency",
    "is_active",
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
    params = conninfo_to_dict(require_postgres())
    host = str(params.get("host") or "localhost")
    port = str(params.get("port") or "5432")
    configured = os.environ.get("PGPASSFILE")
    # libpq's default: %APPDATA%\postgresql\pgpass.conf on Windows, else ~/.pgpass.
    default = (
        Path(os.environ.get("APPDATA", "")) / "postgresql" / "pgpass.conf"
        if os.name == "nt"
        else Path.home() / ".pgpass"
    )
    try:
        lines = (
            (Path(configured) if configured else default)
            .read_text(encoding="utf-8")
            .splitlines()
        )
    except OSError:
        pytest.fail("libpq password file cannot be read for northwind_ro")
    for line in lines:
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


def _add_user(url: str, login: str, role: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s)",
            (login, login, role, Passwords().hash(PASSWORD)),
        )


def _add_admin(url: str) -> None:
    _add_user(url, "s2c3-admin", "admin")


def _login(client: TestClient, login: str = "s2c3-admin") -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"login": login, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


def _connection(name: str, password: str) -> dict[str, object]:
    host, port = target_host_port()
    return {
        "name": name,
        "host": host,
        "port": port,
        "dbname": "northwind",
        "username": "northwind_ro",
        "secret_provider": "local_aead",
        "secret": {"password": password},
        "default_budget": {"row_cap": 1, "byte_cap": 67108864},
    }


def _target_stubs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def connection_test(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        calls.append("connection_test")
        return {"ok": True, "latency_ms": 1, "server_version": "test"}

    async def grant_audit(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        calls.append("grant_audit")
        return {
            "checked_at": "2026-09-24T00:00:00Z",
            "server_version": "test",
            "current_user": "test",
            "superuser": False,
            "createdb": False,
            "can_temp": False,
            "write_capability_warning": False,
            "schemas": [],
            "tables": [],
            "functions": [],
        }

    monkeypatch.setattr("sqlplus.targets.connection_test", connection_test)
    monkeypatch.setattr("sqlplus.targets.grant_audit", grant_audit)
    return calls


def _connection_count(url: str) -> int:
    with psycopg.connect(url) as conn:
        return int(conn.execute("SELECT count(*) FROM connection").fetchone()[0])


async def _load_target_row(
    app: FastAPI, connection_id: int
) -> dict[str, object] | None:
    async with assist_connection(app.state.assist_pool) as conn:
        cursor = await conn.execute(
            f"SELECT {', '.join(_TARGET_COLUMNS)} FROM connection WHERE id = %(id)s",
            {"id": connection_id},
        )
        row = await cursor.fetchone()
    return None if row is None else dict(zip(_TARGET_COLUMNS, row, strict=True))


async def _lease_once(app: FastAPI, connection_id: int) -> None:
    async def load_row() -> dict[str, object] | None:
        return await _load_target_row(app, connection_id)

    registry = app.state.target_pools
    async with registry.lease(connection_id, load_row, timeout_s=3.0) as conn:
        await conn.execute("SELECT 1")


@contextmanager
def _audit_role() -> Iterator[dict[str, object]]:
    """A disposable target with effective INSERT, TEMP and EXECUTE grants."""
    admin_url = require_postgres()
    role = "sqlplus_s2c3_" + secrets.token_hex(8)
    password = "s2c3-" + secrets.token_hex(16)
    try:
        with throwaway_database(admin_url) as target_url:
            params = conninfo_to_dict(target_url)
            host = str(params.get("host") or "localhost")
            port = int(params.get("port") or 5432)
            dbname = str(params["dbname"])
            with psycopg.connect(target_url) as conn:
                database_identifier = sql.Identifier(dbname)
                role_identifier = sql.Identifier(role)
                conn.execute(
                    sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                        database_identifier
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
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        role_identifier, sql.Literal(password)
                    )
                )
                conn.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        database_identifier, role_identifier
                    )
                )
                conn.execute(
                    sql.SQL("GRANT TEMPORARY ON DATABASE {} TO {}").format(
                        database_identifier, role_identifier
                    )
                )
                conn.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA audit_fixture TO {}").format(
                        role_identifier
                    )
                )
                conn.execute(
                    sql.SQL("GRANT SELECT, INSERT ON audit_fixture.items TO {}").format(
                        role_identifier
                    )
                )
                conn.execute(
                    sql.SQL(
                        "GRANT EXECUTE ON FUNCTION audit_fixture.extra_function() TO {}"
                    ).format(role_identifier)
                )
            yield {
                "host": host,
                "port": port,
                "dbname": dbname,
                "username": role,
                "password": password,
            }
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


@contextmanager
def _silent_listener() -> Iterator[int]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    release = threading.Event()

    def stall() -> None:
        try:
            connection, _ = listener.accept()
            try:
                release.wait(5)
            finally:
                connection.close()
        finally:
            listener.close()

    thread = threading.Thread(target=stall)
    thread.start()
    try:
        yield int(listener.getsockname()[1])
    finally:
        release.set()
        thread.join(timeout=6)


def test_admin_connections_create_list_patch_and_diagnostics(
    db_url: str, client: TestClient
) -> None:
    """Create is write-only, D11 pages safely, and audit persists."""
    _add_admin(db_url)
    csrf = _login(client)
    password = _northwind_password()
    headers = {"X-CSRF-Token": csrf}

    created = client.post(
        "/api/v1/admin/connections", json=_connection("Zulu", password), headers=headers
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert set(body) == {
        "connection_id",
        "name",
        "host",
        "port",
        "dbname",
        "username",
        "sslmode",
        "secret_provider",
        "secret_configured",
        "default_budget",
        "max_concurrency",
        "is_active",
        "grant_audit",
    }
    assert body["secret_configured"] is True
    assert body["grant_audit"]["superuser"] is False
    assert password not in created.text

    another = client.post(
        "/api/v1/admin/connections",
        json=_connection("alpha", password),
        headers=headers,
    )
    assert another.status_code == 201, another.text
    first_page = client.get("/api/v1/admin/connections?limit=1")
    assert first_page.status_code == 200, first_page.text
    assert first_page.json()["items"][0]["name"] == "alpha"
    cursor = first_page.json()["next_cursor"]
    assert isinstance(cursor, str)
    second_page = client.get(f"/api/v1/admin/connections?limit=1&cursor={cursor}")
    assert second_page.status_code == 200, second_page.text
    assert second_page.json()["items"][0]["name"] == "Zulu"
    assert (
        client.get(
            f"/api/v1/admin/connections?search=alpha&cursor={cursor}"
        ).status_code
        == 400
    )

    connection_id = body["connection_id"]
    # S12-TARGET-06: a new host takes the secret in the same PATCH.
    patched = client.patch(
        f"/api/v1/admin/connections/{connection_id}",
        json={
            "host": "127.0.0.1",
            "secret_provider": "local_aead",
            "secret": {"password": password},
        },
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["grant_audit"] == {}
    audited = client.post(
        f"/api/v1/admin/connections/{connection_id}/grant-audit", headers=headers
    )
    assert audited.status_code == 200, audited.text
    assert audited.json()["superuser"] is False
    tested = client.post(
        f"/api/v1/admin/connections/{connection_id}/test", headers=headers
    )
    assert tested.status_code == 200, tested.text
    assert password not in tested.text
    with psycopg.connect(db_url) as conn:
        secret_payload = conn.execute(
            "SELECT secret_payload FROM connection WHERE id = %s", (connection_id,)
        ).fetchone()[0]
    assert set(secret_payload) == {"key_version", "nonce", "ciphertext", "tag"}
    assert password not in str(secret_payload)


def test_http_grant_audit_for_northwind_ro_is_initial_and_persisted(
    db_url: str, client: TestClient
) -> None:
    """SEC-S2C-03: create stores the same minimal audit later returned."""
    _add_admin(db_url)
    csrf = _login(client)
    response = client.post(
        "/api/v1/admin/connections",
        json=_connection("northwind-http", _northwind_password()),
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    initial = response.json()["grant_audit"]
    assert initial["superuser"] is False
    assert initial["createdb"] is False
    assert initial["can_temp"] is False
    assert initial["write_capability_warning"] is False
    assert initial["schemas"] == [{"name": "public", "privileges": ["USAGE"]}]
    assert initial["tables"]
    assert all(table["privileges"] == ["SELECT"] for table in initial["tables"])
    assert initial["functions"] == []

    connection_id = response.json()["connection_id"]
    repeated = client.post(
        f"/api/v1/admin/connections/{connection_id}/grant-audit",
        headers={"X-CSRF-Token": csrf},
    )
    assert repeated.status_code == 200, repeated.text
    with psycopg.connect(db_url) as conn:
        stored = conn.execute(
            "SELECT grant_audit FROM connection WHERE id = %s", (connection_id,)
        ).fetchone()[0]
    assert stored == repeated.json()


def test_http_grant_audit_warns_for_effective_write_temp_and_execute(
    db_url: str, client: TestClient
) -> None:
    """SEC-S2C-04: diagnostics enumerate unsafe effective target grants."""
    _add_admin(db_url)
    csrf = _login(client)
    with _audit_role() as target:
        body = {
            **_connection("unsafe-http", str(target["password"])),
            "host": target["host"],
            "port": target["port"],
            "dbname": target["dbname"],
            "username": target["username"],
        }
        response = client.post(
            "/api/v1/admin/connections",
            json=body,
            headers={"X-CSRF-Token": csrf},
        )
    assert response.status_code == 201, response.text
    audit = response.json()["grant_audit"]
    assert audit["write_capability_warning"] is True
    assert audit["can_temp"] is True
    assert any("INSERT" in table["privileges"] for table in audit["tables"])
    assert audit["functions"] == [
        {"name": "audit_fixture.extra_function()", "privileges": ["EXECUTE"]}
    ]


def test_admin_connection_guard_precedes_lookup_and_target_contact(
    db_url: str, client: TestClient
) -> None:
    _add_user(db_url, "s2c3-author", "author")
    _add_user(db_url, "s2c3-viewer", "viewer")
    assert client.get("/api/v1/admin/connections").status_code == 401
    endpoints = (
        ("get", "/api/v1/admin/connections"),
        ("post", "/api/v1/admin/connections"),
        ("get", "/api/v1/admin/connections/1"),
        ("patch", "/api/v1/admin/connections/1"),
        ("post", "/api/v1/admin/connections/1/test"),
        ("post", "/api/v1/admin/connections/1/grant-audit"),
    )
    for login in ("s2c3-author", "s2c3-viewer"):
        csrf = _login(client, login)
        for method, path in endpoints:
            if method == "get":
                response = client.get(path)
            else:
                response = getattr(client, method)(
                    path,
                    json={"name": "never-reached"},
                    headers={"X-CSRF-Token": csrf},
                )
            assert response.status_code == 403, response.text
            assert response.json()["error_class"] == "denied"
        csrf_missing = client.post("/api/v1/admin/connections", json={})
        assert csrf_missing.status_code == 403
        assert csrf_missing.json()["error_class"] == "csrf"
    assert client.app.state.target_pools.connect_counter.attempts == 0


def test_connection_secret_values_never_escape_dtos_logs_or_local_envelope(
    db_url: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SEC-S2C-05: local plaintext and env configuration remain write-only."""
    _add_admin(db_url)
    env_var = "SQLPLUS_TARGET_PASSWORD_S2C3_" + secrets.token_hex(8).upper()
    caplog.set_level(logging.DEBUG)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    with _audit_role() as target:
        local_password = str(target["password"])
        env_value = local_password
        monkeypatch.setenv(env_var, env_value)
        body = {
            **_connection("write-only", local_password),
            "host": target["host"],
            "port": target["port"],
            "dbname": target["dbname"],
            "username": target["username"],
        }
        created = client.post("/api/v1/admin/connections", json=body, headers=headers)
        assert created.status_code == 201, created.text
        connection_id = created.json()["connection_id"]
        with psycopg.connect(db_url) as conn:
            envelope = conn.execute(
                "SELECT secret_payload FROM connection WHERE id = %s", (connection_id,)
            ).fetchone()[0]
        assert set(envelope) == {"key_version", "nonce", "ciphertext", "tag"}
        assert local_password not in str(envelope)

        responses = [created]
        responses.append(
            client.patch(
                f"/api/v1/admin/connections/{connection_id}",
                json={
                    "secret_provider": "env",
                    "secret": {"env_var": env_var},
                },
                headers=headers,
            )
        )
        responses.extend(
            (
                client.get(f"/api/v1/admin/connections/{connection_id}"),
                client.get("/api/v1/admin/connections"),
                client.post(
                    f"/api/v1/admin/connections/{connection_id}/test", headers=headers
                ),
                client.post(
                    f"/api/v1/admin/connections/{connection_id}/grant-audit",
                    headers=headers,
                ),
            )
        )
        assert all(response.status_code in {200, 201} for response in responses)
        body_text = "".join(response.text for response in responses)
        output = capsys.readouterr()
        logs = caplog.text + output.out + output.err
        for sentinel in (
            local_password,
            env_var,
            env_value,
            str(envelope["nonce"]),
            str(envelope["ciphertext"]),
            str(envelope["tag"]),
        ):
            assert sentinel not in body_text
            assert sentinel not in logs
        for envelope_field in ("key_version", "nonce", "ciphertext", "tag"):
            assert envelope_field not in body_text
            assert envelope_field not in logs
        assert all("secret_configured" in response.text for response in responses[:4])
        with psycopg.connect(db_url) as conn:
            provider, payload = conn.execute(
                "SELECT secret_provider, secret_payload FROM connection WHERE id = %s",
                (connection_id,),
            ).fetchone()
        assert provider == "env"
        assert payload == {"env_var": env_var}


def test_create_failures_rollback_before_insert_and_duplicate_skips_target(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Typed target/secret failures leave no row; conflict is pre-contact."""
    _add_admin(db_url)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    password = _northwind_password()
    baseline = _connection_count(db_url)

    wrong = client.post(
        "/api/v1/admin/connections",
        json=_connection("wrong-password", "s2c3-wrong-password"),
        headers=headers,
    )
    assert wrong.status_code == 503, wrong.text
    assert wrong.json()["error_class"] == "connection"
    assert _connection_count(db_url) == baseline

    monkeypatch.setattr("sqlplus.targets.TARGET_TEST_AUDIT_TIMEOUT_S", 1.0)
    with _silent_listener() as port:
        timed_out = client.post(
            "/api/v1/admin/connections",
            json={**_connection("silent", password), "host": "127.0.0.1", "port": port},
            headers=headers,
        )
    assert timed_out.status_code == 504, timed_out.text
    assert timed_out.json()["error_class"] == "timeout"
    assert _connection_count(db_url) == baseline

    missing_env = "SQLPLUS_TARGET_PASSWORD_S2C3_MISSING_" + secrets.token_hex(8).upper()
    missing = client.post(
        "/api/v1/admin/connections",
        json={
            **_connection("missing-env", password),
            "secret_provider": "env",
            "secret": {"env_var": missing_env},
        },
        headers=headers,
    )
    assert missing.status_code == 503, missing.text
    assert missing.json()["details"] == {"message_key": "secrets.unavailable"}
    assert _connection_count(db_url) == baseline

    target_calls = _target_stubs(monkeypatch)
    first = client.post(
        "/api/v1/admin/connections",
        json=_connection("Duplicate", password),
        headers=headers,
    )
    assert first.status_code == 201, first.text
    target_calls.clear()
    attempts_before_duplicate = client.app.state.target_pools.connect_counter.attempts
    duplicate = client.post(
        "/api/v1/admin/connections",
        json=_connection("duplicate", password),
        headers=headers,
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error_class"] == "conflict"
    assert target_calls == []
    assert (
        client.app.state.target_pools.connect_counter.attempts
        == attempts_before_duplicate
    )


def test_budget_boundaries_and_patch_shape(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_admin(db_url)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}

    async def connection_test(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        return {"ok": True, "latency_ms": 1, "server_version": "test"}

    async def grant_audit(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        return {
            "checked_at": "2026-09-24T00:00:00Z",
            "server_version": "test",
            "current_user": "test",
            "superuser": False,
            "createdb": False,
            "can_temp": False,
            "write_capability_warning": False,
            "schemas": [],
            "tables": [],
            "functions": [],
        }

    monkeypatch.setattr("sqlplus.targets.connection_test", connection_test)
    monkeypatch.setattr("sqlplus.targets.grant_audit", grant_audit)
    password = "budget-password"
    at_ceiling = _connection("ceiling", password)
    at_ceiling["default_budget"] = dict(CONNECTION_BUDGET_CEILINGS)
    created = client.post("/api/v1/admin/connections", json=at_ceiling, headers=headers)
    assert created.status_code == 201, created.text
    at_one = _connection("one", password)
    at_one["default_budget"] = {key: 1 for key in CONNECTION_BUDGET_CEILINGS}
    control = client.post("/api/v1/admin/connections", json=at_one, headers=headers)
    assert control.status_code == 201, control.text
    invalid_budgets = ({"unknown": 1}, {"row_cap": True}) + tuple(
        {key: ceiling + 1} for key, ceiling in CONNECTION_BUDGET_CEILINGS.items()
    )
    for invalid_budget in invalid_budgets:
        rejected = _connection("bad" + str(len(invalid_budget)), password)
        rejected["default_budget"] = invalid_budget
        assert (
            client.post(
                "/api/v1/admin/connections", json=rejected, headers=headers
            ).status_code
            == 400
        )
    connection_id = created.json()["connection_id"]
    for body in ({}, {"secret": {"password": password}}, {"secret_provider": "env"}):
        assert (
            client.patch(
                f"/api/v1/admin/connections/{connection_id}",
                json=body,
                headers=headers,
            ).status_code
            == 400
        )
    for limit in ("0", "101", "9" * 4301):
        assert client.get(f"/api/v1/admin/connections?limit={limit}").status_code == 400
    assert (
        client.get(
            "/api/v1/admin/connections",
            params={"limit": "0" * 4300 + "1"},
        ).status_code
        == 200
    )


def test_connection_ddl_text_boundaries_are_accepted(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connection models mirror the DDL's btrim and raw-length predicates."""
    _add_admin(db_url)
    _target_stubs(monkeypatch)
    headers = {"X-CSRF-Token": _login(client)}
    write = {
        **_connection(" " + "n" * 256 + " ", "boundary-password"),
        "host": " " + "h" * 255 + " ",
        # Such a host is remote: S12-TARGET-01 admits it with verify-full only.
        "sslmode": "verify-full",
        "dbname": " ",
        "username": " ",
    }
    patch = {
        "name": " " + "p" * 256 + " ",
        "host": " " + "q" * 255 + " ",
        "dbname": " ",
        "username": " ",
        "secret_provider": "local_aead",
        "secret": {"password": "boundary-password"},
    }
    assert ConnectionWrite.model_validate(write).name == write["name"]
    assert PatchConnectionRequest.model_validate(patch).name == patch["name"]
    created = client.post("/api/v1/admin/connections", json=write, headers=headers)
    assert created.status_code == 201, created.text
    updated = client.patch(
        f"/api/v1/admin/connections/{created.json()['connection_id']}",
        json=patch,
        headers=headers,
    )
    assert updated.status_code == 200, updated.text


def test_patch_conflict_reset_invalidation_and_inactive_admission(
    db_url: str, client: TestClient
) -> None:
    """PATCH locks/commits before pool retirement and deactivation admission."""
    _add_admin(db_url)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    password = _northwind_password()
    first = client.post(
        "/api/v1/admin/connections",
        json=_connection("patch-first", password),
        headers=headers,
    )
    second = client.post(
        "/api/v1/admin/connections",
        json=_connection("patch-second", password),
        headers=headers,
    )
    assert first.status_code == second.status_code == 201
    connection_id = int(first.json()["connection_id"])

    for body, expected in (
        ({"secret": {"password": password}}, 400),
        ({"secret_provider": "env"}, 400),
        ({"name": "PATCH-SECOND"}, 409),
    ):
        response = client.patch(
            f"/api/v1/admin/connections/{connection_id}", json=body, headers=headers
        )
        assert response.status_code == expected, response.text
    missing = client.patch(
        "/api/v1/admin/connections/999999",
        json={"name": "missing"},
        headers=headers,
    )
    assert missing.status_code == 404, missing.text

    client.portal.call(_lease_once, client.app, connection_id)
    registry = client.app.state.target_pools
    old_pool = registry._entries[connection_id].pool
    changed = client.patch(
        f"/api/v1/admin/connections/{connection_id}",
        json={
            "host": "127.0.0.1",
            "secret_provider": "local_aead",
            "secret": {"password": password},
        },
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["grant_audit"] == {}
    assert old_pool.closed is True
    assert connection_id not in registry._entries

    inactive = client.patch(
        f"/api/v1/admin/connections/{connection_id}",
        json={"is_active": False},
        headers=headers,
    )
    assert inactive.status_code == 200, inactive.text
    attempts = registry.connect_counter.attempts
    with pytest.raises(targets.TargetInactive):
        client.portal.call(_lease_once, client.app, connection_id)
    assert registry.connect_counter.attempts == attempts


def test_diagnostics_allow_inactive_ignore_bodies_unknown_and_unopenable_secret(
    db_url: str, client: TestClient
) -> None:
    _add_admin(db_url)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    created = client.post(
        "/api/v1/admin/connections",
        json=_connection("inactive-diagnostics", _northwind_password()),
        headers=headers,
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["connection_id"]
    assert (
        client.patch(
            f"/api/v1/admin/connections/{connection_id}",
            json={"is_active": False},
            headers=headers,
        ).status_code
        == 200
    )
    for suffix in ("test", "grant-audit"):
        response = client.post(
            f"/api/v1/admin/connections/{connection_id}/{suffix}", headers=headers
        )
        assert response.status_code == 200, response.text
        body_ignored = client.post(
            f"/api/v1/admin/connections/{connection_id}/{suffix}",
            json={},
            headers=headers,
        )
        assert body_ignored.status_code == 200, body_ignored.text
        assert set(body_ignored.json()) == set(response.json())
        unknown = client.post(
            f"/api/v1/admin/connections/999999/{suffix}", headers=headers
        )
        assert unknown.status_code == 404, unknown.text

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection SET secret_payload = %s WHERE id = %s",
            (
                Jsonb(
                    {
                        "key_version": 999,
                        "nonce": "x",
                        "ciphertext": "x",
                        "tag": "x",
                    }
                ),
                connection_id,
            ),
        )
    for suffix in ("test", "grant-audit"):
        unavailable = client.post(
            f"/api/v1/admin/connections/{connection_id}/{suffix}", headers=headers
        )
        assert unavailable.status_code == 503, unavailable.text
        assert unavailable.json()["details"] == {"message_key": "secrets.unavailable"}


def test_stale_keyring_write_helpers_are_service_unavailable(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new app on another key version must not turn helper failures into 500."""
    _add_admin(db_url)

    target_calls: list[str] = []

    async def connection_test(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        target_calls.append("connection_test")
        return {"ok": True, "latency_ms": 1, "server_version": "test"}

    async def grant_audit(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        target_calls.append("grant_audit")
        return {
            "checked_at": "2026-09-24T00:00:00Z",
            "server_version": "test",
            "current_user": "test",
            "superuser": False,
            "createdb": False,
            "can_temp": False,
            "write_capability_warning": False,
            "schemas": [],
            "tables": [],
            "functions": [],
        }

    monkeypatch.setattr("sqlplus.targets.connection_test", connection_test)
    monkeypatch.setattr("sqlplus.targets.grant_audit", grant_audit)
    csrf = _login(client)
    created = client.post(
        "/api/v1/admin/connections",
        json=_connection("version-one", "version-one-password"),
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["connection_id"]
    target_calls.clear()
    with psycopg.connect(db_url) as conn:
        before = conn.execute(
            "SELECT id, name, secret_provider, secret_payload FROM connection ORDER BY id"
        ).fetchall()

    monkeypatch.setenv("SQLPLUS_SECRET_KEY_VERSION", "2")
    stale_app = create_app()
    stale_app.state.passwords = Passwords()
    with TestClient(
        stale_app, base_url=BASE_URL, raise_server_exceptions=False
    ) as stale:
        stale_csrf = _login(stale)
        headers = {"X-CSRF-Token": stale_csrf}
        responses = (
            stale.post(
                "/api/v1/admin/connections",
                json=_connection("new-local", "new-local-password"),
                headers=headers,
            ),
            stale.post(
                "/api/v1/admin/connections",
                json={
                    **_connection("new-env", "unused"),
                    "secret_provider": "env",
                    "secret": {"env_var": "SQLPLUS_TARGET_PASSWORD_S2C3_STALE"},
                },
                headers=headers,
            ),
            stale.patch(
                f"/api/v1/admin/connections/{connection_id}",
                json={
                    "secret_provider": "local_aead",
                    "secret": {"password": "replacement-password"},
                },
                headers=headers,
            ),
        )
        for response in responses:
            assert response.status_code == 503, response.text
            assert response.json()["error_class"] == "service_unavailable"
            assert response.json()["details"] == {"message_key": "secrets.unavailable"}
        assert target_calls == []
        assert stale_app.state.target_pools.connect_counter.attempts == 0

    with psycopg.connect(db_url) as conn:
        after = conn.execute(
            "SELECT id, name, secret_provider, secret_payload FROM connection ORDER BY id"
        ).fetchall()
    assert after == before


def test_secret_patch_holds_maintenance_lock_before_connection_row(
    db_url: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The API's shared lock makes rotate fail fast instead of deadlocking."""
    from sqlplus.routes import admin as admin_routes

    _add_admin(db_url)
    _target_stubs(monkeypatch)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    created = client.post(
        "/api/v1/admin/connections",
        json=_connection("maintenance", "maintenance-password"),
        headers=headers,
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["connection_id"]
    original = admin_routes.envelope_for_row
    lock_acquired = threading.Event()
    release = threading.Event()

    async def paused_envelope_for_row(*args: Any, **kwargs: Any) -> dict[str, object]:
        lock_acquired.set()
        await asyncio.to_thread(release.wait, 5)
        return await original(*args, **kwargs)

    monkeypatch.setattr(admin_routes, "envelope_for_row", paused_envelope_for_row)
    result: dict[str, object] = {}

    def patch_in_thread() -> None:
        result["response"] = client.patch(
            f"/api/v1/admin/connections/{connection_id}",
            json={
                "secret_provider": "local_aead",
                "secret": {"password": "replacement-password"},
            },
            headers=headers,
        )

    patch_thread = threading.Thread(target=patch_in_thread)
    patch_thread.start()
    assert lock_acquired.wait(5)
    rotate_env = "S2C3_ROTATE_" + secrets.token_hex(8).upper()
    monkeypatch.setenv(rotate_env, secrets.token_urlsafe(32))
    assert (
        cli_main(
            ["secrets", "rotate", "--new-key-version", "2", "--new-key-env", rotate_env]
        )
        == 1
    )
    assert (
        "sqlplus: secrets rotate: maintenance lock is held" in capsys.readouterr().err
    )
    release.set()
    patch_thread.join(timeout=5)
    assert not patch_thread.is_alive()
    response = result.get("response")
    assert response is not None
    assert response.status_code == 200, response.text


def test_list_cursor_filters_and_literal_search_controls(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D11 signs endpoint/filter state and never gives LIKE wildcards meaning."""
    _add_admin(db_url)
    _target_stubs(monkeypatch)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    for name in ("delta", "Bravo", "charlie", "alpha", "echo", "foxtrot"):
        response = client.post(
            "/api/v1/admin/connections",
            json=_connection(name, "list-password"),
            headers=headers,
        )
        assert response.status_code == 201, response.text

    names: list[str] = []
    cursor: str | None = None
    while True:
        params = {"limit": "2"}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get("/api/v1/admin/connections", params=params)
        assert page.status_code == 200, page.text
        payload = page.json()
        names.extend(item["name"] for item in payload["items"])
        cursor = payload["next_cursor"]
        if cursor is None:
            break
    assert names == ["alpha", "Bravo", "charlie", "delta", "echo", "foxtrot"]

    first = client.get("/api/v1/admin/connections", params={"limit": "2"})
    cursor = first.json()["next_cursor"]
    assert isinstance(cursor, str)
    accepted = client.get(
        "/api/v1/admin/connections", params={"limit": "2", "cursor": cursor}
    )
    assert accepted.status_code == 200, accepted.text
    payload, mac = cursor.split(".")
    tampered_payload = client.get(
        "/api/v1/admin/connections",
        params={
            "limit": "2",
            "cursor": ("A" if payload[0] != "A" else "B") + payload[1:] + "." + mac,
        },
    )
    tampered_mac = client.get(
        "/api/v1/admin/connections",
        params={
            "limit": "2",
            "cursor": payload + "." + ("A" if mac[0] != "A" else "B") + mac[1:],
        },
    )
    mismatched_filter = client.get(
        "/api/v1/admin/connections",
        params={"limit": "2", "is_active": "true", "cursor": cursor},
    )
    master = decode_master_key(client.app.state.settings.secret_key.get_secret_value())
    assert master is not None
    foreign = cursors.encode(
        master, "admin.users", {"is_active": None, "search": None}, ("alpha", 1)
    )
    foreign_response = client.get(
        "/api/v1/admin/connections", params={"cursor": foreign}
    )
    for response in (
        tampered_payload,
        tampered_mac,
        mismatched_filter,
        foreign_response,
        client.get("/api/v1/admin/connections?limit=1&limit=2"),
        client.get("/api/v1/admin/connections?unknown=1"),
    ):
        assert response.status_code == 400, response.text

    for name in ("MiXeD Ω", "100% sales", "a_b", "axb"):
        response = client.post(
            "/api/v1/admin/connections",
            json=_connection(name, "list-password"),
            headers=headers,
        )
        assert response.status_code == 201, response.text
    for search, expected in (
        ("mixed", {"MiXeD Ω"}),
        ("Ω", {"MiXeD Ω"}),
        ("%", {"100% sales"}),
        ("_", {"a_b"}),
    ):
        response = client.get("/api/v1/admin/connections", params={"search": search})
        assert response.status_code == 200, response.text
        assert {item["name"] for item in response.json()["items"]} == expected


def test_connection_guards_cover_all_six_rows_before_lookup_or_target(
    db_url: str, client: TestClient
) -> None:
    _add_user(db_url, "s2c3-guard-author", "author")
    _add_user(db_url, "s2c3-guard-viewer", "viewer")
    paths = (
        ("get", "/api/v1/admin/connections"),
        ("post", "/api/v1/admin/connections"),
        ("get", "/api/v1/admin/connections/1"),
        ("patch", "/api/v1/admin/connections/1"),
        ("post", "/api/v1/admin/connections/1/test"),
        ("post", "/api/v1/admin/connections/1/grant-audit"),
    )
    for method, path in paths:
        response = (
            getattr(client, method)(path, json={})
            if method != "get"
            else client.get(path)
        )
        assert response.status_code == 401, response.text

    for login in ("s2c3-guard-author", "s2c3-guard-viewer"):
        csrf = _login(client, login)
        for method, path in paths:
            if method == "get":
                response = client.get(path)
            else:
                response = getattr(client, method)(
                    path, json={}, headers={"X-CSRF-Token": csrf}
                )
            assert response.status_code == 403, response.text
            assert response.json()["error_class"] == "denied"
        for method, path in paths:
            if method == "get":
                continue
            response = getattr(client, method)(path, json={})
            assert response.status_code == 403, response.text
            assert response.json()["error_class"] == "csrf"
    assert client.app.state.target_pools.connect_counter.attempts == 0


def test_admin_csrf_precedes_lookup_for_existing_and_unknown_connections(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Admin mutation CSRF rejects before any row or target operation."""
    _add_admin(db_url)
    target_calls = _target_stubs(monkeypatch)
    csrf = _login(client)
    headers = {"X-CSRF-Token": csrf}
    created = client.post(
        "/api/v1/admin/connections",
        json=_connection("csrf-existing", "csrf-password"),
        headers=headers,
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["connection_id"]
    with psycopg.connect(db_url) as conn:
        before = conn.execute(
            "SELECT host, grant_audit FROM connection WHERE id = %s", (connection_id,)
        ).fetchone()
        count_before = int(
            conn.execute("SELECT count(*) FROM connection").fetchone()[0]
        )
    target_calls.clear()
    attempts = client.app.state.target_pools.connect_counter.attempts
    calls: list[tuple[str, str, dict[str, object]]] = [
        ("post", "/api/v1/admin/connections", _connection("csrf-new", "csrf-password")),
    ]
    for candidate in (connection_id, "999999"):
        base = f"/api/v1/admin/connections/{candidate}"
        calls.extend(
            (
                ("patch", base, {"host": "127.0.0.1"}),
                ("post", base + "/test", {}),
                ("post", base + "/grant-audit", {}),
            )
        )
    for method, path, body in calls:
        response = getattr(client, method)(path, json=body)
        assert response.status_code == 403, response.text
        assert response.json()["error_class"] == "csrf"
    with psycopg.connect(db_url) as conn:
        after = conn.execute(
            "SELECT host, grant_audit FROM connection WHERE id = %s", (connection_id,)
        ).fetchone()
        count_after = int(conn.execute("SELECT count(*) FROM connection").fetchone()[0])
    assert after == before
    assert count_after == count_before
    assert target_calls == []
    assert client.app.state.target_pools.connect_counter.attempts == attempts


def test_grant_audit_lock_prevents_stale_audit_after_concurrent_patch(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PATCH waits for audit's row lock and then clears that old audit."""
    _add_admin(db_url)
    _target_stubs(monkeypatch)
    headers = {"X-CSRF-Token": _login(client)}
    created = client.post(
        "/api/v1/admin/connections",
        json=_connection("audit-lock", "audit-lock-password"),
        headers=headers,
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["connection_id"]
    audit_started = threading.Event()
    release_audit = threading.Event()
    result: dict[str, object] = {}

    async def paused_grant_audit(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        audit_started.set()
        await asyncio.to_thread(release_audit.wait, 5)
        return {
            "checked_at": "2026-09-24T00:00:00Z",
            "server_version": "test",
            "current_user": "test",
            "superuser": False,
            "createdb": False,
            "can_temp": False,
            "write_capability_warning": False,
            "schemas": [],
            "tables": [],
            "functions": [],
        }

    monkeypatch.setattr("sqlplus.targets.grant_audit", paused_grant_audit)

    def audit_in_thread() -> None:
        result["audit"] = client.post(
            f"/api/v1/admin/connections/{connection_id}/grant-audit", headers=headers
        )

    def patch_in_thread() -> None:
        result["patch"] = client.patch(
            f"/api/v1/admin/connections/{connection_id}",
            json={
                "host": "127.0.0.1",
                "secret_provider": "local_aead",
                "secret": {"password": "audit-lock-password"},
            },
            headers=headers,
        )

    audit_thread = threading.Thread(target=audit_in_thread)
    patch_thread = threading.Thread(target=patch_in_thread)
    audit_thread.start()
    try:
        assert audit_started.wait(5)
        patch_thread.start()
        patch_thread.join(timeout=0.2)
        assert patch_thread.is_alive()
    finally:
        release_audit.set()
        audit_thread.join(timeout=5)
        patch_thread.join(timeout=5)
    assert not audit_thread.is_alive()
    assert not patch_thread.is_alive()
    audit = result.get("audit")
    patch = result.get("patch")
    assert audit is not None and audit.status_code == 200, audit.text
    assert patch is not None and patch.status_code == 200, patch.text
    final = client.get(f"/api/v1/admin/connections/{connection_id}")
    assert final.status_code == 200, final.text
    assert final.json()["host"] == "127.0.0.1"
    assert final.json()["grant_audit"] == {}

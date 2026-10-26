"""S12-TARGET-06: an env secret names a target password, and stays put.

An admin could name any variable of the API process (`SQLPLUS_SECRET_KEY`,
`SQLPLUS_DATABASE_URL`) as the password of a target of their choice, and a
PATCH of host or port sent the stored password to the new endpoint. Now an
`env` secret names only `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` (128 characters
at most), a row stored before with another name never reads its variable,
and a new host or port takes the secret in the same PATCH.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
import test_admin_connections_s2c3 as admin
from alembic import command
from conftest import SENTINEL_SECRET_KEY
from pgutil import (
    alembic_config,
    require_postgres,
    target_host_port,
    throwaway_database,
    upgrade_head,
)
from psycopg.errors import CheckViolation
from psycopg.types.json import Jsonb
from test_target_tls_s12 import REMOTE_HOST, _lease, _signed_in
from tlsutil import PgDouble

from sqlplus import targets
from sqlplus.loop import install_windows_selector_event_loop_policy
from sqlplus.secrets import Keyring, SecretsUnavailable

install_windows_selector_event_loop_policy()

NAME = "SQLPLUS_TARGET_PASSWORD_S12_T06"
LONGEST = "SQLPLUS_TARGET_PASSWORD_" + "A" * 104
SENTINEL = "s12-t06-variable-value-sentinel"
REFUSED = [
    "SQLPLUS_SECRET_KEY",
    "SQLPLUS_DATABASE_URL",
    "PGPASSWORD",
    "S2C1_TARGET_PASSWORD",
    "SQLPLUS_TARGET_PASSWORD_",
    "SQLPLUS_TARGET_PASSWORD_e2e",
    "sqlplus_target_password_E2E",
    "XSQLPLUS_TARGET_PASSWORD_E2E",
    "SQLPLUS_TARGET_PASSWORD_A-B",
    "SQLPLUS_TARGET_PASSWORD_Ä",
    " SQLPLUS_TARGET_PASSWORD_E2E",
    f"{NAME}\n",
    LONGEST + "A",
]
_COLUMNS = (
    "name, host, port, dbname, username, sslmode, secret_provider,"
    " secret_payload, default_budget, max_concurrency, is_active, grant_audit"
)


class _Environ(dict[str, str]):
    """The environment as resolve_password sees it; records every read."""

    def __init__(self, values: dict[str, str]) -> None:
        super().__init__(values)
        self.reads: list[str] = []

    def get(self, key: str, default: Any = None) -> Any:
        self.reads.append(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> str:
        self.reads.append(key)
        return super().__getitem__(key)


@pytest.fixture
def keyring() -> Keyring:
    return Keyring.from_encoded(SENTINEL_SECRET_KEY, 1)


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        admin._add_admin(url)
        yield url


def _env_row(env_var: str, *, port: int = 5432) -> dict[str, object]:
    return {
        "id": 1206,
        "host": "127.0.0.1",
        "port": port,
        "dbname": "northwind",
        "username": "northwind_ro",
        "sslmode": "disable",
        "secret_provider": "env",
        "secret_payload": {"env_var": env_var},
        "max_concurrency": 1,
        "is_active": True,
    }


def _env_write(name: str, env_var: str = NAME) -> dict[str, object]:
    return {
        **admin._connection(name, "unused"),
        "secret_provider": "env",
        "secret": {"env_var": env_var},
    }


def _stored(url: str, connection_id: int | str) -> tuple[object, ...]:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM connection WHERE id = %s", (int(connection_id),)
        ).fetchone()
    assert row is not None
    return tuple(row)


def _insert_legacy(url: str, env_var: str) -> int:
    """A row stored before S12-TARGET-06, when any variable name was taken."""
    host, port = target_host_port()
    with psycopg.connect(url) as conn:
        conn.execute("ALTER TABLE connection DISABLE TRIGGER connection_env_var_trg")
        row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, sslmode,"
            " secret_provider, secret_payload) VALUES ('legacy-env', %s, %s,"
            " 'northwind', 'northwind_ro', 'prefer', 'env', %s) RETURNING id",
            (host, port, Jsonb({"env_var": env_var})),
        ).fetchone()
        conn.execute("ALTER TABLE connection ENABLE TRIGGER connection_env_var_trg")
    assert row is not None
    return int(row[0])


def _refused(response: Any, message_key: str) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["error_class"] == "invalid_request"
    assert response.json()["details"] == {"message_key": message_key}


# ---------------------------------------------------------------------------
# The name of an env secret.


@pytest.mark.parametrize("name", [NAME, LONGEST, "SQLPLUS_TARGET_PASSWORD_1"])
def test_a_target_password_variable_is_allowed(name: str) -> None:
    assert targets.env_var_allowed(name) is True


@pytest.mark.parametrize("name", REFUSED)
def test_every_other_name_is_refused(name: str) -> None:
    assert targets.env_var_allowed(name) is False


@pytest.mark.parametrize("name", ["SQLPLUS_SECRET_KEY", "S2C1_TARGET_PASSWORD"])
def test_a_stored_other_name_is_refused_before_the_environment_is_read(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    environ = _Environ({name: SENTINEL, NAME: SENTINEL})
    monkeypatch.setattr(targets, "os", SimpleNamespace(environ=environ))
    with pytest.raises(SecretsUnavailable) as caught:
        targets.resolve_password(_env_row(name), keyring)
    assert environ.reads == []
    assert SENTINEL not in str(caught.value)
    # FALSE-REJECT CONTROL: a target password variable is read and used.
    assert targets.resolve_password(_env_row(NAME), keyring) == SENTINEL
    assert environ.reads == [NAME]


@pytest.mark.parametrize("entry", ["test", "audit", "lease"])
def test_a_stored_other_name_reaches_no_target(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    """The master key never becomes the password of an admin's server."""
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", SENTINEL)
    with PgDouble(auth="cleartext") as double:
        row = _env_row("SQLPLUS_SECRET_KEY", port=double.port)
        counter = targets.TargetConnectCounter()
        call = {
            "test": lambda: targets.connection_test(
                row, keyring, timeout_s=5.0, counter=counter
            ),
            "audit": lambda: targets.grant_audit(
                row, keyring, timeout_s=5.0, counter=counter
            ),
            "lease": lambda: _lease(
                targets.TargetPoolRegistry(keyring, counter=counter), row
            ),
        }[entry]
        with pytest.raises(SecretsUnavailable):
            asyncio.run(call())
    assert counter.attempts == 0
    assert double.attempts == []


# ---------------------------------------------------------------------------
# Create and PATCH.


def test_create_and_patch_refuse_every_other_name_and_write_nothing(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = admin._target_stubs(monkeypatch)
    with _signed_in() as (client, headers):
        baseline = admin._connection_count(db_url)
        for name in REFUSED:
            response = client.post(
                "/api/v1/admin/connections",
                json=_env_write("s12-t06-refused", name),
                headers=headers,
            )
            _refused(response, "request.invalid")
            assert name.strip() not in response.text
        assert calls == []
        assert admin._connection_count(db_url) == baseline

        created = client.post(
            "/api/v1/admin/connections",
            json=_env_write("s12-t06-env"),
            headers=headers,
        )
        assert created.status_code == 201, created.text
        connection_id = created.json()["connection_id"]
        url = f"/api/v1/admin/connections/{connection_id}"
        before = _stored(db_url, connection_id)
        _host, port = target_host_port()
        for name in REFUSED:
            for body in (
                {"secret_provider": "env", "secret": {"env_var": name}},
                {
                    "port": port + 1,
                    "secret_provider": "env",
                    "secret": {"env_var": name},
                },
            ):
                _refused(
                    client.patch(url, json=body, headers=headers), "request.invalid"
                )
                assert _stored(db_url, connection_id) == before
        for name in (LONGEST, NAME):
            patched = client.patch(
                url,
                json={"secret_provider": "env", "secret": {"env_var": name}},
                headers=headers,
            )
            assert patched.status_code == 200, patched.text
            assert _stored(db_url, connection_id)[7] == {"env_var": name}
        longest = client.post(
            "/api/v1/admin/connections",
            json=_env_write("s12-t06-longest", LONGEST),
            headers=headers,
        )
        assert longest.status_code == 201, longest.text


def test_a_new_host_or_port_without_the_secret_is_refused_and_writes_nothing(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = admin._target_stubs(monkeypatch)
    with _signed_in() as (client, headers):
        created = client.post(
            "/api/v1/admin/connections",
            json={
                **admin._connection("s12-t06-endpoint", "first"),
                "host": "localhost",
            },
            headers=headers,
        )
        assert created.status_code == 201, created.text
        connection_id = created.json()["connection_id"]
        url = f"/api/v1/admin/connections/{connection_id}"
        port = int(created.json()["port"])
        before = _stored(db_url, connection_id)
        registry = client.app.state.target_pools
        attempts = registry.connect_counter.attempts
        calls.clear()
        for body in (
            {"port": port + 1},
            {"host": "127.0.0.1"},
            {"host": "127.0.0.1", "port": port + 1},
            # Fields allowed alone are not written with a refused endpoint.
            {"name": "s12-t06-renamed", "is_active": False, "port": port + 1},
            {"dbname": "other", "max_concurrency": 2, "host": "127.0.0.1"},
        ):
            _refused(
                client.patch(url, json=body, headers=headers),
                "connection.secret_required",
            )
            assert _stored(db_url, connection_id) == before, body
        # A remote host below verify-full is refused for TLS first.
        _refused(
            client.patch(url, json={"host": REMOTE_HOST}, headers=headers),
            "connection.tls_required",
        )
        assert _stored(db_url, connection_id) == before

        # The stored endpoint sent again is no new endpoint: the audit stays.
        same = client.patch(
            url, json={"host": "localhost", "port": port}, headers=headers
        )
        assert same.status_code == 200, same.text
        assert same.json()["grant_audit"] == created.json()["grant_audit"] != {}
        # The other connect fields need no secret and clear the audit.
        others = client.patch(
            url,
            json={"dbname": "other", "username": "other_ro", "sslmode": "require"},
            headers=headers,
        )
        assert others.status_code == 200, others.text
        assert others.json()["grant_audit"] == {}
        # With the secret one PATCH moves the endpoint; an env variable that
        # is not set is no reason to refuse: PATCH never contacts the target.
        monkeypatch.delenv(NAME, raising=False)
        for body in (
            {
                "port": port + 1,
                "secret_provider": "local_aead",
                "secret": {"password": "second"},
            },
            {
                "host": "127.0.0.1",
                "port": port + 2,
                "secret_provider": "env",
                "secret": {"env_var": NAME},
            },
        ):
            moved = client.patch(url, json=body, headers=headers)
            assert moved.status_code == 200, moved.text
            assert moved.json()["grant_audit"] == {}
        assert client.get(url).json()["host"] == "127.0.0.1"
        assert client.get(url).json()["port"] == port + 2
        assert calls == []
        assert registry.connect_counter.attempts == attempts


def test_a_row_stored_with_another_name_never_reads_it_and_can_be_fixed(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rename and deactivate stay open: the trigger checks secret writes only."""
    monkeypatch.setenv("S2C1_TARGET_PASSWORD", admin._northwind_password())
    assert os.environ["SQLPLUS_SECRET_KEY"]
    with _signed_in() as (client, headers):
        for name in ("SQLPLUS_SECRET_KEY", "S2C1_TARGET_PASSWORD"):
            connection_id = _insert_legacy(db_url, name)
            url = f"/api/v1/admin/connections/{connection_id}"
            registry = client.app.state.target_pools
            attempts = registry.connect_counter.attempts
            for suffix in ("test", "grant-audit"):
                response = client.post(f"{url}/{suffix}", headers=headers)
                assert response.status_code == 503, response.text
                assert response.json()["details"] == {
                    "message_key": "secrets.unavailable"
                }
            with pytest.raises(SecretsUnavailable):
                client.portal.call(admin._lease_once, client.app, connection_id)
            assert registry.connect_counter.attempts == attempts
            for body in (
                {"name": f"legacy-{name.lower()}"},
                {"is_active": False},
                {"is_active": True},
            ):
                response = client.patch(url, json=body, headers=headers)
                assert response.status_code == 200, (body, response.text)
            fixed = client.patch(
                url,
                json={"secret_provider": "env", "secret": {"env_var": NAME}},
                headers=headers,
            )
            assert fixed.status_code == 200, fixed.text
            assert _stored(db_url, connection_id)[7] == {"env_var": NAME}
            with psycopg.connect(db_url) as conn:
                conn.execute("DELETE FROM connection WHERE id = %s", (connection_id,))


def test_migration_keeps_a_row_with_another_name_and_refuses_new_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        command.upgrade(alembic_config(), "0002")
        insert = (
            "INSERT INTO connection (name, host, dbname, username, secret_provider,"
            " secret_payload) VALUES (%s, 'localhost', 'northwind', 'northwind_ro',"
            " 'env', %s) RETURNING id"
        )
        with psycopg.connect(url) as conn:
            row = conn.execute(
                insert, ("before", Jsonb({"env_var": "SQLPLUS_SECRET_KEY"}))
            ).fetchone()
        assert row is not None
        upgrade_head()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(
                "UPDATE connection SET name = 'kept', is_active = false WHERE id = %s",
                (row[0],),
            )
            for statement, params in (
                (insert, ("after", Jsonb({"env_var": "SQLPLUS_DATABASE_URL"}))),
                (
                    "UPDATE connection SET secret_payload = secret_payload"
                    " WHERE id = %s",
                    (row[0],),
                ),
            ):
                with pytest.raises(CheckViolation) as caught:
                    conn.execute(statement, params)
                assert caught.value.diag.constraint_name == "connection_env_var_trg"
            conn.execute(insert, ("after", Jsonb({"env_var": NAME})))
            names = conn.execute(
                "SELECT name, secret_payload FROM connection ORDER BY id"
            ).fetchall()
        assert names == [
            ("kept", {"env_var": "SQLPLUS_SECRET_KEY"}),
            ("after", {"env_var": NAME}),
        ]

"""S12-TARGET-01: a remote target verifies its server; the TLS profile is SQLplus's.

A target off the API host is reached only with sslmode=verify-full, anchored
in SQLPLUS_TARGET_SSLROOTCERT, and no PG* variable or ~/.postgresql file of
the API process changes how a target connect authenticates. TLS cases run
against the wire double of tlsutil: what it records is what a server in that
position learns from one connect.
"""

from __future__ import annotations

import asyncio
import secrets
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
import test_admin_connections_s2c3 as admin
from conftest import SENTINEL_SECRET_KEY
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from test_targets_s2c2 import _northwind_password
from tlsutil import PgDouble, empty_crl_pem, issue

from sqlplus import targets
from sqlplus.app import create_app
from sqlplus.config import SettingsError, load_settings
from sqlplus.loop import install_windows_selector_event_loop_policy
from sqlplus.passwords import Passwords
from sqlplus.secrets import Keyring, SecretsUnavailable, seal

install_windows_selector_event_loop_policy()

ROOTCERT_VAR = "SQLPLUS_TARGET_SSLROOTCERT"
ROOTCERT_MESSAGE = (
    f'{ROOTCERT_VAR} must be "system" or an absolute path to a readable PEM '
    "file of CA certificates"
)
PASSWORD = "s12-target-tls-password-sentinel"
# The double asks for SCRAM: a mechanism it records is a client past TLS.
SCRAM = "SCRAM-SHA-256"
REMOTE_HOST = "s12-remote-host-sentinel.example.test"
SSLMODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")
WEAK_SSLMODES = SSLMODES[:-1]
# Everything of the API process environment that could reach a target connect.
_AMBIENT = (
    "PGHOSTADDR",
    "PGSERVICE",
    "PGSSLMODE",
    "PGSSLROOTCERT",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLCERTMODE",
    "PGSSLMINPROTOCOLVERSION",
    "PGGSSENCMODE",
    "PGREQUIREAUTH",
    "PGCHANNELBINDING",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


@dataclass(frozen=True)
class Pki:
    ca: Path
    other_ca: Path
    server: tuple[Path, Path]
    wrong_name: tuple[Path, Path]
    mitm: tuple[Path, Path]
    client: tuple[Path, Path]
    crl: Path


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Pki:
    directory = tmp_path_factory.mktemp("s12-pki")
    ca = issue("SQLplus S12 test CA", authority=True)
    other_ca = issue("SQLplus S12 other CA", authority=True)
    crl = directory / "ca.crl"
    crl.write_bytes(empty_crl_pem(ca).encode("ascii"))
    return Pki(
        ca=ca.write(directory, "ca")[0],
        other_ca=other_ca.write(directory, "other-ca")[0],
        server=issue(
            "127.0.0.1", issuer=ca, dns=("localhost",), ips=("127.0.0.1",)
        ).write(directory, "server"),
        wrong_name=issue(
            "other.example.test", issuer=ca, dns=("other.example.test",)
        ).write(directory, "wrong-name"),
        # Self-signed for the right names: what a man in the middle can show.
        mitm=issue("127.0.0.1", dns=("localhost",), ips=("127.0.0.1",)).write(
            directory, "mitm"
        ),
        client=issue("northwind_ro", issuer=ca, client=True).write(directory, "client"),
        crl=crl,
    )


@pytest.fixture(autouse=True)
def no_ambient_libpq_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _AMBIENT:
        monkeypatch.delenv(name, raising=False)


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


@contextmanager
def _signed_in() -> Iterator[tuple[TestClient, dict[str, str]]]:
    """A new app, so it reads SQLPLUS_TARGET_SSLROOTCERT as the test set it."""
    application = create_app()
    application.state.passwords = Passwords()
    with TestClient(
        application, base_url=admin.BASE_URL, raise_server_exceptions=False
    ) as client:
        yield client, {"X-CSRF-Token": admin._login(client)}


def _row(
    keyring: Keyring,
    *,
    host: str = "127.0.0.1",
    port: int = 5432,
    sslmode: str = "verify-full",
    password: str = PASSWORD,
) -> dict[str, object]:
    return {
        "id": 1201,
        "host": host,
        "port": port,
        "dbname": "northwind",
        "username": "northwind_ro",
        "sslmode": sslmode,
        "secret_provider": "local_aead",
        "secret_payload": seal(
            keyring, "connection", 1201, "secret_payload", {"password": password}
        ),
        "max_concurrency": 1,
        "is_active": True,
    }


def _unopenable(row: dict[str, object]) -> dict[str, object]:
    bad = {"key_version": 1, "nonce": "bad", "ciphertext": "bad", "tag": "bad"}
    return {**row, "secret_payload": bad}


def _server(pki: Pki, which: str = "server", **kwargs: Path) -> PgDouble:
    cert, key = getattr(pki, which)
    return PgDouble(cert=cert, key=key, **kwargs)


def _connect_refused(row: dict[str, object], keyring: Keyring, **kwargs: Any) -> None:
    """One connection test; the double lets nobody in."""
    with pytest.raises(targets.TargetConnectionFailed):
        asyncio.run(targets.connection_test(row, keyring, timeout_s=5.0, **kwargs))


async def _lease(registry: targets.TargetPoolRegistry, row: dict[str, object]) -> None:
    async def load_row() -> dict[str, object]:
        return row

    try:
        async with registry.lease(int(row["id"]), load_row, timeout_s=5.0) as conn:
            await conn.execute("SELECT 1")
    finally:
        await registry.close()


async def _tested(*_args: Any, **_kwargs: Any) -> dict[str, object]:
    return {"ok": True, "latency_ms": 1, "server_version": "test"}


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "127.0.0.1",
        "127.8.9.10",
        "::1",
        "/var/run/postgresql",
        "/tmp",
        "@sqlplus",
    ],
)
def test_loopback_and_socket_hosts_are_local(host: str) -> None:
    assert targets.is_local_host(host) is True
    assert all(targets.tls_policy_allows(host, mode) for mode in SSLMODES)


@pytest.mark.parametrize(
    "host",
    [
        "LOCALHOST",
        "localhost.",
        "db.localhost",
        "127.1",
        "0.0.0.0",
        "::",
        "10.0.0.5",
        "db.example.test",
        "localhost,db.example.test",
        "/tmp,db.example.test",
        " localhost",
        "127.0.0.1 ",
    ],
)
def test_every_other_host_is_remote_and_needs_verify_full(host: str) -> None:
    assert targets.is_local_host(host) is False
    allowed = [mode for mode in SSLMODES if targets.tls_policy_allows(host, mode)]
    assert allowed == ["verify-full"]


@pytest.mark.parametrize("sslmode", SSLMODES)
def test_connect_keywords_pin_the_tls_profile(keyring: Keyring, sslmode: str) -> None:
    target = targets.TargetConnection.from_row(_row(keyring, sslmode=sslmode))
    expected: dict[str, object] = {
        "host": "127.0.0.1",
        "hostaddr": "",
        "port": 5432,
        "dbname": "northwind",
        "user": "northwind_ro",
        "password": "pw",
        "sslmode": sslmode,
        "sslcertmode": "disable",
        "gssencmode": "disable",
        "require_auth": "scram-sha-256",
        "ssl_min_protocol_version": "TLSv1.2",
        "channel_binding": "prefer",
        "connect_timeout": 7,
        "application_name": "sqlplus",
        "options": "",
    }
    if sslmode in ("verify-ca", "verify-full"):
        expected["sslrootcert"] = "/anchor/ca.pem"
    assert targets._connect_kwargs(target, "pw", 7, "/anchor/ca.pem") == expected


@pytest.mark.parametrize("sslmode", WEAK_SSLMODES)
def test_remote_row_below_verify_full_opens_no_secret_and_no_socket(
    keyring: Keyring, sslmode: str, caplog: pytest.LogCaptureFixture
) -> None:
    # The secret cannot be opened: reaching it would be SecretsUnavailable.
    row = _unopenable(_row(keyring, host=REMOTE_HOST, sslmode=sslmode))
    counter = targets.TargetConnectCounter()
    for diagnostic in (targets.connection_test, targets.grant_audit):
        with pytest.raises(targets.TargetTlsRequired) as caught:
            asyncio.run(diagnostic(row, keyring, counter=counter))
        assert caught.value.message_key == "connection.tls_required"
        assert REMOTE_HOST not in str(caught.value)
    assert counter.attempts == 0
    registry = targets.TargetPoolRegistry(keyring)
    with pytest.raises(targets.TargetConnectionFailed):
        asyncio.run(_lease(registry, row))
    assert registry.connect_counter.attempts == 0
    assert REMOTE_HOST not in caplog.text


def test_remote_row_with_verify_full_goes_on_to_its_secret(keyring: Keyring) -> None:
    """FALSE-REJECT CONTROL: the same unopenable row passes the TLS check."""
    row = _unopenable(_row(keyring, host=REMOTE_HOST))
    with pytest.raises(SecretsUnavailable):
        asyncio.run(targets.connection_test(row, keyring))
    with pytest.raises(SecretsUnavailable):
        asyncio.run(_lease(targets.TargetPoolRegistry(keyring), row))


@pytest.mark.parametrize("sslmode", ["verify-ca", "verify-full"])
def test_configured_anchor_verifies_the_server_before_the_password(
    keyring: Keyring, pki: Pki, sslmode: str
) -> None:
    with _server(pki) as double:
        row = _row(keyring, port=double.port, sslmode=sslmode)
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert [(a.tls, a.handshake_error) for a in double.attempts] == [(True, None)]
    assert double.mechanisms == [SCRAM]


def test_default_anchor_is_the_system_store_never_pgsslrootcert(
    keyring: Keyring, pki: Pki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PGSSLROOTCERT", str(pki.ca))
    with _server(pki) as double:
        _connect_refused(_row(keyring, port=double.port), keyring)
    assert [a.tls for a in double.attempts] == [True]
    assert double.mechanisms == []


def test_system_store_is_openssls_and_follows_ssl_cert_file(
    keyring: Keyring, pki: Pki, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deployment, not libpq's PG* setup, decides what `system` trusts."""
    monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca))
    with _server(pki) as double:
        _connect_refused(_row(keyring, port=double.port), keyring)
    assert double.mechanisms == [SCRAM]


def test_anchor_of_another_authority_refuses_the_server(
    keyring: Keyring, pki: Pki
) -> None:
    with _server(pki) as double:
        row = _row(keyring, port=double.port)
        _connect_refused(row, keyring, sslrootcert=str(pki.other_ca))
    assert [a.tls for a in double.attempts] == [True]
    assert double.mechanisms == []


def test_replaced_anchor_file_applies_from_the_next_connect(
    keyring: Keyring, pki: Pki, tmp_path: Path
) -> None:
    """CA rotation: libpq reads the file at each physical connect."""
    anchor = tmp_path / "anchor.pem"
    anchor.write_bytes(pki.other_ca.read_bytes())
    with _server(pki) as double:
        _connect_refused(
            _row(keyring, port=double.port), keyring, sslrootcert=str(anchor)
        )
        assert double.mechanisms == []
        anchor.write_bytes(pki.ca.read_bytes())
        _connect_refused(
            _row(keyring, port=double.port), keyring, sslrootcert=str(anchor)
        )
    assert double.mechanisms == [SCRAM]


def test_verify_full_checks_the_host_name_and_verify_ca_does_not(
    keyring: Keyring, pki: Pki
) -> None:
    with _server(pki, "wrong_name") as double:
        row = _row(keyring, port=double.port)
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert double.mechanisms == []
    with _server(pki, "wrong_name") as double:
        row = _row(keyring, port=double.port, sslmode="verify-ca")
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert double.mechanisms == [SCRAM]


def test_a_self_signed_server_reaches_the_login_only_below_verify_ca(
    keyring: Keyring, pki: Pki
) -> None:
    """Why a remote host needs verify-full: `require` encrypts to anyone."""
    with _server(pki, "mitm") as double:
        row = _row(keyring, port=double.port)
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert double.mechanisms == []
    with _server(pki, "mitm") as double:
        # A weak mode never gets the anchor: with a root file libpq would
        # check the CA even for `require`.
        row = _row(keyring, port=double.port, sslmode="require")
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert [a.tls for a in double.attempts] == [True]
    assert double.mechanisms == [SCRAM]


def test_localhost_is_verified_against_its_dns_name(keyring: Keyring, pki: Pki) -> None:
    with _server(pki) as double:
        row = _row(keyring, host="localhost", port=double.port)
        _connect_refused(row, keyring, sslrootcert=str(pki.ca))
    assert double.mechanisms == [SCRAM]


@pytest.mark.parametrize("sslmode", ["require", "verify-full"])
def test_ambient_client_certificate_is_never_presented(
    keyring: Keyring, pki: Pki, monkeypatch: pytest.MonkeyPatch, sslmode: str
) -> None:
    cert, key = pki.client
    monkeypatch.setenv("PGSSLCERT", str(cert))
    monkeypatch.setenv("PGSSLKEY", str(key))
    anchor = {"sslrootcert": str(pki.ca)} if sslmode == "verify-full" else {}
    with _server(pki, client_ca=pki.ca) as double:
        _connect_refused(
            _row(keyring, port=double.port, sslmode=sslmode), keyring, **anchor
        )
    assert [(a.tls, a.client_certificate) for a in double.attempts] == [(True, False)]
    assert double.mechanisms == [SCRAM]


def test_socket_directory_host_stays_a_socket_under_pghostaddr(
    keyring: Keyring, pki: Pki, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _server(pki) as double:
        monkeypatch.setenv("PGHOSTADDR", "127.0.0.1")
        host = "/s12-no-socket-" + secrets.token_hex(4)
        _connect_refused(
            _row(keyring, host=host, port=double.port, sslmode="prefer"), keyring
        )
    assert double.attempts == []


def test_pool_connects_with_the_anchor_of_its_registry(
    keyring: Keyring, pki: Pki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PGSSLROOTCERT", str(pki.ca))
    registry = targets.TargetPoolRegistry(keyring)
    assert registry.sslrootcert == "system"
    with _server(pki) as double:
        with pytest.raises(targets.TargetConnectionFailed):
            asyncio.run(_lease(registry, _row(keyring, port=double.port)))
    assert [a.tls for a in double.attempts] == [True]
    assert double.mechanisms == []
    registry = targets.TargetPoolRegistry(keyring, sslrootcert=str(pki.ca))
    with _server(pki) as double:
        with pytest.raises(targets.TargetConnectionFailed):
            asyncio.run(_lease(registry, _row(keyring, port=double.port)))
    assert double.mechanisms == [SCRAM]


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PGGSSENCMODE", "require"),
        ("PGREQUIREAUTH", "gss"),
        ("PGSSLCERTMODE", "require"),
        ("PGCHANNELBINDING", "require"),
    ],
)
def test_ambient_auth_variables_leave_a_target_connect_unchanged(
    keyring: Keyring, monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    password = _northwind_password()
    host, port = target_host_port()
    # Plaintext to the local test server: each value alone fails that connect.
    row = _row(keyring, host=host, port=port, sslmode="disable", password=password)
    monkeypatch.setenv(variable, value)
    assert asyncio.run(targets.connection_test(row, keyring))["ok"] is True


def test_create_refuses_a_remote_host_below_verify_full(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = admin._target_stubs(monkeypatch)
    with _signed_in() as (client, headers):
        baseline = admin._connection_count(db_url)
        for index, sslmode in enumerate((None, *WEAK_SSLMODES)):
            body = {
                **admin._connection(f"remote-{index}", PASSWORD),
                "host": REMOTE_HOST,
            }
            if sslmode is not None:
                body["sslmode"] = sslmode
            refused = client.post(
                "/api/v1/admin/connections", json=body, headers=headers
            )
            assert refused.status_code == 400, refused.text
            assert refused.json()["error_class"] == "invalid_request"
            assert refused.json()["details"] == {
                "message_key": "connection.tls_required"
            }
            assert REMOTE_HOST not in refused.text
        assert calls == []
        assert admin._connection_count(db_url) == baseline
        for name, host, sslmode in (
            ("remote-verified", REMOTE_HOST, "verify-full"),
            ("loopback-plain", "127.0.0.1", "disable"),
            ("socket-plain", "/var/run/postgresql", "prefer"),
        ):
            body = {
                **admin._connection(name, PASSWORD),
                "host": host,
                "sslmode": sslmode,
            }
            created = client.post(
                "/api/v1/admin/connections", json=body, headers=headers
            )
            assert created.status_code == 201, created.text
    assert calls == ["connection_test", "grant_audit"] * 3


def test_patch_checks_the_host_and_sslmode_it_would_store(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin._target_stubs(monkeypatch)
    with _signed_in() as (client, headers):
        created = client.post(
            "/api/v1/admin/connections",
            json={**admin._connection("patched", PASSWORD), "host": "localhost"},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        url = f"/api/v1/admin/connections/{created.json()['connection_id']}"
        # S12-TARGET-06: a new host takes the secret in the same PATCH; the
        # TLS refusal comes first.
        secret = {"secret_provider": "local_aead", "secret": {"password": PASSWORD}}
        for body, status, stored in (
            ({"host": REMOTE_HOST}, 400, ("localhost", "prefer")),
            (
                {"host": REMOTE_HOST, "sslmode": "verify-ca"},
                400,
                ("localhost", "prefer"),
            ),
            ({"sslmode": "verify-full"}, 200, ("localhost", "verify-full")),
            ({"host": REMOTE_HOST, **secret}, 200, (REMOTE_HOST, "verify-full")),
            ({"sslmode": "require"}, 400, (REMOTE_HOST, "verify-full")),
            (
                {"host": "127.0.0.1", "sslmode": "disable", **secret},
                200,
                ("127.0.0.1", "disable"),
            ),
        ):
            response = client.patch(url, json=body, headers=headers)
            assert response.status_code == status, (body, response.text)
            if status == 400:
                assert response.json()["details"] == {
                    "message_key": "connection.tls_required"
                }
            current = client.get(url).json()
            assert (current["host"], current["sslmode"]) == stored


def test_stored_remote_row_below_verify_full_is_kept_but_never_reached(
    db_url: str,
) -> None:
    with _signed_in() as (client, headers):
        created = client.post(
            "/api/v1/admin/connections",
            json=admin._connection("legacy", _northwind_password()),
            headers=headers,
        )
        assert created.status_code == 201, created.text
        connection_id = int(created.json()["connection_id"])
        # A row stored before S12-TARGET-01: a remote host with sslmode prefer.
        with psycopg.connect(db_url) as conn:
            conn.execute(
                "UPDATE connection SET host = %s WHERE id = %s",
                (REMOTE_HOST, connection_id),
            )
        url = f"/api/v1/admin/connections/{connection_id}"
        registry = client.app.state.target_pools
        attempts = registry.connect_counter.attempts
        for suffix in ("test", "grant-audit"):
            response = client.post(f"{url}/{suffix}", headers=headers)
            assert response.status_code == 503, response.text
            assert response.json()["error_class"] == "connection"
            assert response.json()["details"] == {
                "message_key": "connection.tls_required"
            }
        with pytest.raises(targets.TargetConnectionFailed):
            client.portal.call(admin._lease_once, client.app, connection_id)
        assert registry.connect_counter.attempts == attempts
        # S12-TARGET-06: a new port without the secret is refused.
        moved = client.patch(url, json={"port": 6543}, headers=headers)
        assert moved.status_code == 400, moved.text
        assert moved.json()["details"] == {"message_key": "connection.secret_required"}
        for body in (
            {"name": "legacy-renamed"},
            {"is_active": False},
            {"is_active": True},
            {
                "port": 6543,
                "secret_provider": "local_aead",
                "secret": {"password": _northwind_password()},
            },
        ):
            response = client.patch(url, json=body, headers=headers)
            assert response.status_code == 200, (body, response.text)
        refused = client.patch(url, json={"sslmode": "require"}, headers=headers)
        assert refused.status_code == 400, refused.text
        assert refused.json()["details"] == {"message_key": "connection.tls_required"}
        repaired = client.patch(url, json={"sslmode": "verify-full"}, headers=headers)
        assert repaired.status_code == 200, repaired.text


@pytest.mark.parametrize("configured", [True, False])
def test_every_admin_connect_uses_the_configured_anchor(
    db_url: str, monkeypatch: pytest.MonkeyPatch, pki: Pki, configured: bool
) -> None:
    if configured:
        monkeypatch.setenv(ROOTCERT_VAR, str(pki.ca))
    connection_test, grant_audit = targets.connection_test, targets.grant_audit
    with _server(pki) as double, _signed_in() as (client, headers):
        anchor = str(pki.ca) if configured else "system"
        assert client.app.state.target_pools.sslrootcert == anchor
        body = {
            **admin._connection("anchored", PASSWORD),
            "host": "127.0.0.1",
            "port": double.port,
            "sslmode": "verify-full",
        }
        # Create: its connection test, then (that one stubbed) its grant audit.
        for stub in (None, _tested):
            if stub is not None:
                monkeypatch.setattr("sqlplus.targets.connection_test", stub)
            refused = client.post(
                "/api/v1/admin/connections", json=body, headers=headers
            )
            assert refused.status_code == 503, refused.text
            assert refused.json()["details"] == {"message_key": "connection.failed"}
        admin._target_stubs(monkeypatch)
        created = client.post("/api/v1/admin/connections", json=body, headers=headers)
        assert created.status_code == 201, created.text
        monkeypatch.setattr("sqlplus.targets.connection_test", connection_test)
        monkeypatch.setattr("sqlplus.targets.grant_audit", grant_audit)
        url = f"/api/v1/admin/connections/{created.json()['connection_id']}"
        for suffix in ("test", "grant-audit"):
            response = client.post(f"{url}/{suffix}", headers=headers)
            assert response.status_code == 503, response.text
            assert response.json()["details"] == {"message_key": "connection.failed"}
    assert [a.tls for a in double.attempts] == [True] * 4
    assert double.mechanisms == [SCRAM] * (4 if configured else 0)


@pytest.mark.parametrize("raw", [None, "", "system"])
def test_trust_anchor_defaults_to_the_system_store(
    monkeypatch: pytest.MonkeyPatch, raw: str | None
) -> None:
    if raw is None:
        monkeypatch.delenv(ROOTCERT_VAR, raising=False)
    else:
        monkeypatch.setenv(ROOTCERT_VAR, raw)
    assert load_settings().target_sslrootcert == "system"


def test_trust_anchor_file_is_used_as_given(
    monkeypatch: pytest.MonkeyPatch, pki: Pki
) -> None:
    monkeypatch.setenv(ROOTCERT_VAR, str(pki.ca))
    assert load_settings().target_sslrootcert == str(pki.ca)


@pytest.mark.parametrize(
    "kind",
    ["System", "relative", "missing", "directory", "empty", "garbage", "key", "crl"],
)
def test_unusable_trust_anchor_stops_the_start_without_its_value(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    pki: Pki,
    kind: str,
) -> None:
    if kind == "System":
        raw = kind
    elif kind == "relative":
        # Loadable from the working directory, but libpq would resolve it
        # against whatever directory each connect runs in.
        monkeypatch.chdir(pki.ca.parent)
        raw = pki.ca.name
    elif kind == "missing":
        raw = str(tmp_path / "s12-anchor-sentinel" / "ca.pem")
    elif kind == "directory":
        raw = str(tmp_path)
    elif kind == "crl":
        # It loads, so only the certificate count can tell it anchors nothing.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=str(pki.crl))
        assert context.cert_store_stats() == {"x509": 0, "crl": 1, "x509_ca": 0}
        raw = str(pki.crl)
    else:
        content = {
            "empty": b"",
            "garbage": b"s12 anchor sentinel, not a certificate\n",
            "key": pki.server[1].read_bytes(),
        }[kind]
        path = tmp_path / f"s12-anchor-{kind}.pem"
        path.write_bytes(content)
        raw = str(path)
    monkeypatch.setenv(ROOTCERT_VAR, raw)
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert str(info.value) == ROOTCERT_MESSAGE
    assert info.value.variable == ROOTCERT_VAR
    captured = capsys.readouterr()
    assert captured.err.count(ROOTCERT_MESSAGE) == 1
    assert raw not in captured.out + captured.err

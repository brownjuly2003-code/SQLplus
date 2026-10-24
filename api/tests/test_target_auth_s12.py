"""S12-TARGET-05: a target connect logs in only by SCRAM-SHA-256.

The wire double of tlsutil asks for every other kind of login. libpq answers
none of them: no cleartext or md5 password reaches whoever asks for one, and
a server that lets the client in without an exchange (trust, peer) gets no
session, so an admin cannot open `assist` or another cluster of the API host
under the identity of the API process.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator

import pytest
import test_admin_connections_s2c3 as admin
from conftest import SENTINEL_SECRET_KEY
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from test_target_tls_s12 import PASSWORD, _lease, _row, _signed_in
from test_targets_s2c2 import _northwind_password
from tlsutil import Auth, PgDouble

from sqlplus import targets
from sqlplus.loop import install_windows_selector_event_loop_policy
from sqlplus.secrets import Keyring

install_windows_selector_event_loop_policy()

_Entry = Callable[[dict[str, object], Keyring], Awaitable[object]]
# Every way the API connects to a target: service test, grant audit, a lease.
ENTRIES: dict[str, _Entry] = {
    "test": lambda row, keyring: targets.connection_test(row, keyring, timeout_s=5.0),
    "audit": lambda row, keyring: targets.grant_audit(row, keyring, timeout_s=5.0),
    "lease": lambda row, keyring: _lease(targets.TargetPoolRegistry(keyring), row),
}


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


@pytest.mark.parametrize("entry", sorted(ENTRIES))
@pytest.mark.parametrize("auth", ["cleartext", "md5"])
def test_no_password_answers_a_cleartext_or_md5_request(
    keyring: Keyring, auth: Auth, entry: str
) -> None:
    with PgDouble(auth=auth) as double:
        row = _row(keyring, port=double.port, sslmode="disable")
        with pytest.raises(targets.TargetConnectionFailed):
            asyncio.run(ENTRIES[entry](row, keyring))
    assert [a.startup.get("user") for a in double.attempts] == ["northwind_ro"]
    assert double.passwords == []


@pytest.mark.parametrize("entry", sorted(ENTRIES))
def test_a_server_that_skips_authentication_gets_no_session(
    keyring: Keyring, entry: str
) -> None:
    with PgDouble(auth="trust") as double:
        row = _row(keyring, port=double.port, sslmode="disable")
        with pytest.raises(targets.TargetConnectionFailed):
            asyncio.run(ENTRIES[entry](row, keyring))
    assert [(a.startup.get("user"), a.admitted) for a in double.attempts] == [
        ("northwind_ro", False)
    ]


def test_admin_create_opens_no_server_that_skips_authentication(
    db_url: str,
) -> None:
    """A local cluster with trust or peer would hand the admin its data."""
    with PgDouble(auth="trust") as double, _signed_in() as (client, headers):
        baseline = admin._connection_count(db_url)
        body = {
            **admin._connection("no-auth", PASSWORD),
            "host": "127.0.0.1",
            "port": double.port,
            "sslmode": "disable",
        }
        refused = client.post("/api/v1/admin/connections", json=body, headers=headers)
        assert refused.status_code == 503, refused.text
        assert refused.json()["details"] == {"message_key": "connection.failed"}
        assert admin._connection_count(db_url) == baseline
    assert [a.admitted for a in double.attempts] == [False]


def test_scram_login_to_postgresql_passes(keyring: Keyring) -> None:
    """FALSE-REJECT CONTROL: the test cluster authenticates by scram-sha-256."""
    host, port = target_host_port()
    row = _row(
        keyring,
        host=host,
        port=port,
        sslmode="disable",
        password=_northwind_password(),
    )
    assert asyncio.run(targets.connection_test(row, keyring))["ok"] is True

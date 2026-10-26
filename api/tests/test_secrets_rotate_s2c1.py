"""S2c1 against PostgreSQL: DB CHECK, the write helper, locks and `secrets rotate`.

Throw-away databases (S2a2 fixtures); rows are inserted with SQL because the
HTTP CRUD arrives in S2c3. The restore rehearsal (SEC-S2C-08) copies a
closed fixture database with `CREATE DATABASE … TEMPLATE …`, not
pg_dump/pg_restore: the copy is exact and needs no client binaries.
"""

from __future__ import annotations

import asyncio
import logging
import secrets as stdlib_secrets
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
import test_auth_session as base
from conftest import SENTINEL_SECRET_KEY
from pgutil import (
    NAME_RE,
    _drop_database,
    database_url,
    require_postgres,
)
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from sqlplus import secrets as secret_store
from sqlplus.keys import decode_master_key
from sqlplus.loop import loop_factory

db_url = base.db_url
run_cli = s2b3.run_cli

CURRENT_MASTER = decode_master_key(SENTINEL_SECRET_KEY)
NEW_KEY = "s2c1-new-key-sentinel" + "A" * 22
NEW_MASTER = decode_master_key(NEW_KEY)
WRONG_KEY = "s2c1-wrong-key-sentinel" + "A" * 20
THIRD_KEY = "s2c1-third-key-sentinel" + "A" * 20
assert None not in (CURRENT_MASTER, NEW_MASTER, decode_master_key(WRONG_KEY))
assert decode_master_key(THIRD_KEY) is not None
NEW_ENV = "S2C1_NEW_KEY_ENV_SENTINEL"
PASSWORD = "s2c1-password-sentinel"
AUTH_TOKEN = "s2c1-auth-sentinel"
ENV_VAR_REF = "SQLPLUS_TARGET_PASSWORD_S2C1"
CURRENT = secret_store.Keyring(CURRENT_MASTER, 1)
LOCK_HELD = "sqlplus: secrets rotate: maintenance lock is held\n"


# --- Fixture rows ------------------------------------------------------------------


def _next_id(conn: psycopg.Connection, table: str) -> int:
    row = conn.execute(
        "SELECT nextval(pg_get_serial_sequence(%s, 'id'))", (table,)
    ).fetchone()
    assert row is not None
    return int(row[0])


def insert_connection(
    conn: psycopg.Connection, keyring: secret_store.Keyring, name: str
) -> int:
    row_id = _next_id(conn, "connection")
    envelope = secret_store.seal(
        keyring, "connection", row_id, "secret_payload", {"password": PASSWORD}
    )
    conn.execute(
        "INSERT INTO connection (id, name, host, dbname, username,"
        " secret_provider, secret_payload) OVERRIDING SYSTEM VALUE"
        " VALUES (%s, %s, 'db.example.test', 'northwind', 'reader',"
        " 'local_aead', %s)",
        (row_id, name, Jsonb(envelope)),
    )
    return row_id


def insert_extension(
    conn: psycopg.Connection, keyring: secret_store.Keyring, name: str
) -> int:
    row_id = _next_id(conn, "extension")
    envelope = secret_store.seal(
        keyring, "extension", row_id, "auth_ref", {"token": AUTH_TOKEN}
    )
    conn.execute(
        "INSERT INTO extension (id, kind, name, base_url, auth_ref)"
        " OVERRIDING SYSTEM VALUE VALUES (%s, 'nl', %s, 'https://nl.example.test',"
        " %s)",
        (row_id, name, Jsonb(envelope)),
    )
    return row_id


def build_fixture(url: str, keyring: secret_store.Keyring = CURRENT) -> None:
    """Three local connections, one env connection, one sealed and one
    NULL-auth extension."""
    with psycopg.connect(url) as conn:
        for index in range(3):
            insert_connection(conn, keyring, f"local-{index}")
        conn.execute(
            "INSERT INTO connection (name, host, dbname, username,"
            " secret_provider, secret_payload) VALUES ('env-0', 'db.example.test',"
            " 'northwind', 'reader', 'env', %s)",
            (Jsonb({"env_var": ENV_VAR_REF}),),
        )
        insert_extension(conn, keyring, "nl-sealed")
        conn.execute(
            "INSERT INTO extension (kind, name, base_url)"
            " VALUES ('nl', 'nl-open', 'https://nl2.example.test')"
        )


def snapshot(url: str) -> list[tuple]:
    rows = base.fetch(
        url,
        "SELECT 'connection', id, secret_provider, secret_payload FROM connection"
        " UNION ALL SELECT 'extension', id, 'auth', auth_ref FROM extension"
        " ORDER BY 1, 2",
    )
    return [tuple(row) for row in rows]


def local_envelopes(url: str) -> list[tuple[str, int, str, dict]]:
    return [
        (
            table,
            int(row_id),
            "secret_payload" if table == "connection" else "auth_ref",
            payload,
        )
        for table, row_id, provider, payload in snapshot(url)
        if provider == "local_aead" or (table == "extension" and payload is not None)
    ]


def fixture_sentinels(url: str) -> list[str]:
    envelopes = local_envelopes(url)
    first = envelopes[0][3]
    return [first["nonce"], first["ciphertext"], first["tag"]]


def rotate(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    url: str,
    version: str,
    *,
    new_key: str = NEW_KEY,
    sentinels: list[str] = (),
) -> tuple[int, str, str]:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
    monkeypatch.setenv(NEW_ENV, new_key)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        code, out, err = run_cli(
            [
                "secrets",
                "rotate",
                "--new-key-version",
                version,
                "--new-key-env",
                NEW_ENV,
            ],
            monkeypatch,
        )
    logs = caplog.text
    for secret in (
        SENTINEL_SECRET_KEY,
        NEW_KEY,
        WRONG_KEY,
        THIRD_KEY,
        new_key,
        PASSWORD,
        AUTH_TOKEN,
        NEW_ENV,
        "sqlplus:v1:",
        *sentinels,
    ):
        assert secret not in out
        assert secret not in err
        assert secret not in logs
    assert err.count("\n") <= 1
    return code, out, err


@contextmanager
def template_copy(url: str) -> Iterator[str]:
    """A restored copy of a closed fixture database (CREATE DATABASE TEMPLATE)."""
    admin_url = require_postgres()
    source = conninfo_to_dict(url)["dbname"]
    target = "sqlplus_test_" + stdlib_secrets.token_hex(8)
    assert NAME_RE.fullmatch(str(source)) and NAME_RE.fullmatch(target)
    with psycopg.connect(admin_url, autocommit=True, connect_timeout=3) as conn:
        # The fixture is closed: no session may use a template database.
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE datname = %s AND pid <> pg_backend_pid()",
            (source,),
        )
        conn.execute(f'CREATE DATABASE "{target}" TEMPLATE "{source}"')
        try:
            yield database_url(admin_url, target)
        finally:
            _drop_database(conn, target)


def run_async(coro):
    return asyncio.run(coro, loop_factory=loop_factory)


# --- Codec envelopes pass the DB CHECK; the write helper (SEC-S2C-05 extension) ---


def test_every_produced_envelope_passes_the_db_check(db_url: str) -> None:
    build_fixture(db_url)
    with psycopg.connect(db_url) as conn:
        for index in range(20):
            insert_connection(conn, CURRENT, f"bulk-{index}")
            insert_extension(conn, CURRENT, f"bulk-{index}")
        big = secret_store.Keyring(CURRENT_MASTER, 2147483647)
        insert_connection(conn, big, "max-version")
    stored = local_envelopes(db_url)
    assert len(stored) == 3 + 1 + 40 + 1
    for table, row_id, column, envelope in stored:
        keyring = big if envelope["key_version"] == 2147483647 else CURRENT
        assert secret_store.open(keyring, table, row_id, column, envelope)


def test_sec_s2c_05_extension_helper_stores_the_envelope(db_url: str) -> None:
    plaintext = {"token": AUTH_TOKEN, "scheme": "bearer"}

    async def write() -> int:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            async with conn.transaction():
                row_id, envelope = await secret_store.envelope_for_new_row(
                    conn, CURRENT, "extension", "auth_ref", plaintext
                )
                await conn.execute(
                    "INSERT INTO extension (id, kind, name, base_url, auth_ref)"
                    " OVERRIDING SYSTEM VALUE VALUES"
                    " (%s, 'nl', 'nl-helper', 'https://nl.example.test', %s)",
                    (row_id, Jsonb(envelope)),
                )
            async with conn.transaction():
                conn_id, conn_env = await secret_store.envelope_for_new_row(
                    conn,
                    CURRENT,
                    "connection",
                    "secret_payload",
                    {"password": PASSWORD},
                )
                await conn.execute(
                    "INSERT INTO connection (id, name, host, dbname, username,"
                    " secret_provider, secret_payload) OVERRIDING SYSTEM VALUE"
                    " VALUES (%s, 'helper', 'h.example.test', 'd', 'u',"
                    " 'local_aead', %s)",
                    (conn_id, Jsonb(conn_env)),
                )
        return row_id

    row_id = run_async(write())
    rows = base.fetch(
        db_url,
        "SELECT auth_ref, auth_ref::text, jsonb_typeof(auth_ref -> 'key_version')"
        " FROM extension WHERE id = %s",
        (row_id,),
    )
    assert len(rows) == 1
    envelope, text, version_type = rows[0]
    assert set(envelope) == {"key_version", "nonce", "ciphertext", "tag"}
    assert envelope["key_version"] == 1 and version_type == "number"
    assert AUTH_TOKEN not in text and "bearer" not in text
    assert secret_store.open(CURRENT, "extension", row_id, "auth_ref", envelope) == (
        plaintext
    )
    [(password_text,)] = base.fetch(
        db_url, "SELECT secret_payload::text FROM connection WHERE name = 'helper'"
    )
    assert PASSWORD not in password_text


def test_helper_refuses_a_stale_keyring_and_writes_nothing(db_url: str) -> None:
    build_fixture(db_url, secret_store.Keyring(CURRENT_MASTER, 2))
    before = snapshot(db_url)

    async def write() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            async with conn.transaction():
                await secret_store.envelope_for_new_row(
                    conn, CURRENT, "extension", "auth_ref", {"token": AUTH_TOKEN}
                )
                raise AssertionError("the helper must refuse")

    with pytest.raises(secret_store.SecretsUnavailable) as caught:
        run_async(write())
    assert AUTH_TOKEN not in str(caught.value)
    assert snapshot(db_url) == before

    # FALSE-REJECT CONTROL: the matching keyring writes.
    async def write_current() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            async with conn.transaction():
                await secret_store.envelope_for_row(
                    conn,
                    secret_store.Keyring(CURRENT_MASTER, 2),
                    "connection",
                    1,
                    "secret_payload",
                    {"password": PASSWORD},
                )

    run_async(write_current())


def test_helper_outside_a_transaction_is_a_programming_error(db_url: str) -> None:
    async def write() -> None:
        async with await psycopg.AsyncConnection.connect(
            db_url, autocommit=True
        ) as conn:
            await secret_store.lock_for_write(conn, CURRENT)

    with pytest.raises(RuntimeError):
        run_async(write())


def test_rotate_does_not_wait_for_a_held_write_lock(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url)
    before = snapshot(db_url)
    sentinels = fixture_sentinels(db_url)

    async def contend() -> tuple[int, str, str]:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            async with conn.transaction():
                await secret_store.envelope_for_new_row(
                    conn, CURRENT, "connection", "secret_payload", {"password": "x"}
                )
                result = rotate(monkeypatch, caplog, db_url, "2", sentinels=sentinels)
                raise psycopg.Rollback()
        return result

    code, out, err = run_async(contend())
    assert code == 1
    assert out == ""
    assert err == LOCK_HELD
    assert snapshot(db_url) == before

    # Once the write transaction is gone the same rotation succeeds.
    code, out, err = rotate(monkeypatch, caplog, db_url, "2", sentinels=sentinels)
    assert code == 0, err


# --- SEC-S2C-06: bad tag rolls back; a valid fixture rotates ---------------------


def _inject_bad_tag(url: str) -> None:
    """Flip one tag bit of the last row rotate reaches (the extension)."""
    [(row_id, envelope)] = base.fetch(
        url, "SELECT id, auth_ref FROM extension WHERE auth_ref IS NOT NULL"
    )
    raw = bytearray(secret_store._b64decode(envelope["tag"]))
    raw[0] ^= 0x01
    envelope["tag"] = secret_store._b64encode(bytes(raw))
    with psycopg.connect(url) as conn:
        conn.execute(
            "UPDATE extension SET auth_ref = %s WHERE id = %s",
            (Jsonb(envelope), row_id),
        )


def test_sec_s2c_06_bad_tag_rolls_back_every_row(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url)
    _inject_bad_tag(db_url)
    before = snapshot(db_url)
    code, out, err = rotate(
        monkeypatch, caplog, db_url, "2", sentinels=fixture_sentinels(db_url)
    )
    assert code == 1
    assert out == ""
    assert err == (
        "sqlplus: secrets rotate: an envelope does not open with the current key;"
        " nothing was changed\n"
    )
    assert snapshot(db_url) == before
    assert {
        envelope["key_version"] for *_rest, envelope in local_envelopes(db_url)
    } == {1}


def test_sec_s2c_06_valid_fixture_rotates_to_the_new_version(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url)
    before = snapshot(db_url)
    old = {(t, i): env for t, i, _c, env in local_envelopes(db_url)}
    code, out, err = rotate(
        monkeypatch, caplog, db_url, "2", sentinels=fixture_sentinels(db_url)
    )
    assert code == 0, err
    assert err == ""
    assert out == "rotated key_version 1 -> 2: connections=3 extensions=1\n"

    new = secret_store.Keyring(NEW_MASTER, 2)
    rotated = local_envelopes(db_url)
    assert len(rotated) == 4
    nonces = [envelope["nonce"] for *_rest, envelope in rotated]
    assert len(set(nonces)) == 4
    for table, row_id, column, envelope in rotated:
        assert envelope["key_version"] == 2
        assert envelope["nonce"] != old[(table, row_id)]["nonce"]
        expected = (
            {"password": PASSWORD} if table == "connection" else {"token": AUTH_TOKEN}
        )
        assert secret_store.open(new, table, row_id, column, envelope) == expected
        for stale in (CURRENT, secret_store.Keyring(CURRENT_MASTER, 2)):
            with pytest.raises(secret_store.SecretsUnavailable):
                secret_store.open(stale, table, row_id, column, envelope)
    # Env-provider rows and NULL auth_ref are untouched.
    untouched = [row for row in before if row[2] == "env" or row[3] is None]
    assert len(untouched) == 2
    after = snapshot(db_url)
    assert all(row in after for row in untouched)


# --- SEC-S2C-08: restore rehearsal ------------------------------------------------


def test_sec_s2c_08_restore_needs_the_matching_keyring(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url)
    original = snapshot(db_url)
    sentinels = fixture_sentinels(db_url)
    with template_copy(db_url) as restored:
        assert snapshot(restored) == original

        monkeypatch.delenv("SQLPLUS_SECRET_KEY")
        code, out, err = rotate(monkeypatch, caplog, restored, "2", sentinels=sentinels)
        assert code != 0
        assert out == ""
        assert err == "SQLPLUS_SECRET_KEY is missing or empty\n"
        assert snapshot(restored) == original

        monkeypatch.setenv("SQLPLUS_SECRET_KEY", WRONG_KEY)
        code, out, err = rotate(monkeypatch, caplog, restored, "2", sentinels=sentinels)
        assert code != 0
        assert out == ""
        assert "does not open with the current key" in err
        assert snapshot(restored) == original

        monkeypatch.setenv("SQLPLUS_SECRET_KEY", SENTINEL_SECRET_KEY)
        code, out, err = rotate(monkeypatch, caplog, restored, "2", sentinels=sentinels)
        assert code == 0, err
        assert out == "rotated key_version 1 -> 2: connections=3 extensions=1\n"
        new = secret_store.Keyring(NEW_MASTER, 2)
        for table, row_id, column, envelope in local_envelopes(restored):
            assert envelope["key_version"] == 2
            assert secret_store.open(new, table, row_id, column, envelope)
    # The rehearsal never touched the source.
    assert snapshot(db_url) == original


# --- Version rules ---------------------------------------------------------------


def test_version_not_above_stored_or_foreign_version_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url, secret_store.Keyring(CURRENT_MASTER, 3))
    before = snapshot(db_url)
    sentinels = fixture_sentinels(db_url)
    for version in ("2", "3"):
        code, out, err = rotate(
            monkeypatch, caplog, db_url, version, sentinels=sentinels
        )
        assert code == 1
        assert err == (
            "sqlplus: secrets rotate: --new-key-version must be greater than"
            " every stored key_version\n"
        )
        assert snapshot(db_url) == before
    # Above every stored version, but the stored ones are not the active one.
    code, out, err = rotate(monkeypatch, caplog, db_url, "4", sentinels=sentinels)
    assert code == 1
    assert "carries a key_version other than the active version" in err
    assert snapshot(db_url) == before


def test_mixed_versions_are_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    build_fixture(db_url)
    with psycopg.connect(db_url) as conn:
        insert_extension(conn, secret_store.Keyring(CURRENT_MASTER, 2), "nl-v2")
    before = snapshot(db_url)
    code, out, err = rotate(
        monkeypatch, caplog, db_url, "3", sentinels=fixture_sentinels(db_url)
    )
    assert code == 1
    assert "carries a key_version other than the active version" in err
    assert snapshot(db_url) == before


def test_false_reject_control_empty_tables_and_large_version(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    code, out, err = rotate(monkeypatch, caplog, db_url, "2")
    assert code == 0, err
    assert out == "rotated key_version 1 -> 2: connections=0 extensions=0\n"

    # The operator switched to the new key; rotate again to the largest N.
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", NEW_KEY)
    monkeypatch.setenv("SQLPLUS_SECRET_KEY_VERSION", "2")
    build_fixture(db_url, secret_store.Keyring(NEW_MASTER, 2))
    code, out, err = rotate(
        monkeypatch,
        caplog,
        db_url,
        "2147483647",
        new_key=THIRD_KEY,
        sentinels=fixture_sentinels(db_url),
    )
    assert code == 0, err
    assert out == "rotated key_version 2 -> 2147483647: connections=3 extensions=1\n"
    third = secret_store.Keyring(decode_master_key(THIRD_KEY), 2147483647)
    for table, row_id, column, envelope in local_envelopes(db_url):
        assert envelope["key_version"] == 2147483647
        assert secret_store.open(third, table, row_id, column, envelope)

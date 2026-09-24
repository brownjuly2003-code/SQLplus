"""S2c1 repair 1: the write helper needs READ COMMITTED (F-S2c1-1); seal and
open raise nothing but SecretsUnavailable, whatever the nesting (F-S2c1-2).

Rows are inserted with SQL through the fixtures of test_secrets_rotate_s2c1.py.
"""

from __future__ import annotations

import json

import psycopg
import pytest
import test_secrets_rotate_s2c1 as s2c1
from Cryptodome.Cipher import AES
from psycopg.types.json import Jsonb

from sqlplus import secrets as secret_store
from sqlplus.strict_json import parse_strict_json

db_url = s2c1.db_url
CURRENT = s2c1.CURRENT
ACTIVE = secret_store.Keyring(s2c1.NEW_MASTER, 2)
run_async = s2c1.run_async


def _versions(url: str) -> list[int]:
    return [envelope["key_version"] for *_, envelope in s2c1.local_envelopes(url)]


async def _insert_with_helper(
    conn: psycopg.AsyncConnection, keyring: secret_store.Keyring
) -> int:
    row_id, envelope = await secret_store.envelope_for_new_row(
        conn, keyring, "connection", "secret_payload", {"password": s2c1.PASSWORD}
    )
    await conn.execute(
        "INSERT INTO connection (id, name, host, dbname, username,"
        " secret_provider, secret_payload) OVERRIDING SYSTEM VALUE"
        " VALUES (%s, 'helper', 'db.example.test', 'northwind', 'reader',"
        " 'local_aead', %s)",
        (row_id, Jsonb(envelope)),
    )
    return row_id


# --- F-S2c1-1: the stale check needs a fresh snapshot --------------------------------


def test_repeatable_read_snapshot_before_rotation_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s2c1.build_fixture(db_url)
    sentinels = s2c1.fixture_sentinels(db_url)

    async def scenario() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            await conn.set_isolation_level(psycopg.IsolationLevel.REPEATABLE_READ)
            async with conn.transaction():
                # The snapshot is taken here, before the rotation commits.
                await conn.execute("SELECT count(*) FROM connection")
                code, _, err = s2c1.rotate(
                    monkeypatch, caplog, db_url, "2", sentinels=sentinels
                )
                assert code == 0, err
                await _insert_with_helper(conn, CURRENT)
                raise AssertionError("the helper must refuse")

    with pytest.raises(secret_store.SecretsUnavailable):
        run_async(scenario())
    versions = _versions(db_url)
    assert versions and set(versions) == {2}
    names = [row[0] for row in s2c1.base.fetch(db_url, "SELECT name FROM connection")]
    assert "helper" not in names


@pytest.mark.parametrize(
    "level",
    [psycopg.IsolationLevel.REPEATABLE_READ, psycopg.IsolationLevel.SERIALIZABLE],
)
def test_isolation_above_read_committed_is_refused(
    db_url: str, level: psycopg.IsolationLevel
) -> None:
    s2c1.build_fixture(db_url)
    before = s2c1.snapshot(db_url)

    async def write() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            await conn.set_isolation_level(level)
            async with conn.transaction():
                # Even the matching keyring is refused: the level decides.
                await _insert_with_helper(conn, CURRENT)

    with pytest.raises(secret_store.SecretsUnavailable) as caught:
        run_async(write())
    assert s2c1.PASSWORD not in str(caught.value)
    assert s2c1.snapshot(db_url) == before


def test_read_committed_stale_keyring_after_rotation_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s2c1.build_fixture(db_url)
    code, _, err = s2c1.rotate(
        monkeypatch, caplog, db_url, "2", sentinels=s2c1.fixture_sentinels(db_url)
    )
    assert code == 0, err
    before = s2c1.snapshot(db_url)

    async def write() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            await conn.set_isolation_level(psycopg.IsolationLevel.READ_COMMITTED)
            async with conn.transaction():
                await _insert_with_helper(conn, CURRENT)

    with pytest.raises(secret_store.SecretsUnavailable):
        run_async(write())
    assert s2c1.snapshot(db_url) == before


@pytest.mark.parametrize("level", [None, psycopg.IsolationLevel.READ_COMMITTED])
def test_false_reject_control_read_committed_active_keyring_inserts(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    level: psycopg.IsolationLevel | None,
) -> None:
    s2c1.build_fixture(db_url)
    code, _, err = s2c1.rotate(
        monkeypatch, caplog, db_url, "2", sentinels=s2c1.fixture_sentinels(db_url)
    )
    assert code == 0, err

    async def write() -> int:
        async with await psycopg.AsyncConnection.connect(db_url) as conn:
            # None: the server default, READ COMMITTED in PostgreSQL.
            await conn.set_isolation_level(level)
            async with conn.transaction():
                return await _insert_with_helper(conn, ACTIVE)

    row_id = run_async(write())
    stored = s2c1.base.fetch(
        db_url, "SELECT secret_payload FROM connection WHERE id = %s", (row_id,)
    )[0][0]
    assert stored["key_version"] == 2
    assert secret_store.open(
        ACTIVE, "connection", row_id, "secret_payload", stored
    ) == {"password": s2c1.PASSWORD}
    assert set(_versions(db_url)) == {2}


# --- F-S2c1-2: nesting never escapes as RecursionError --------------------------------


def _nested(depth: int) -> list:
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


def test_false_reject_control_600_nested_arrays_round_trip() -> None:
    plaintext = {"token": _nested(600)}
    raw = json.dumps(plaintext).encode("utf-8")
    assert parse_strict_json(raw) == plaintext
    envelope = secret_store.seal(CURRENT, "extension", 7, "auth_ref", plaintext)
    assert secret_store.open(CURRENT, "extension", 7, "auth_ref", envelope) == (
        plaintext
    )


def test_seal_deeper_than_json_can_encode_is_refused() -> None:
    plaintext = {"token": _nested(100_000)}
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.seal(CURRENT, "extension", 7, "auth_ref", plaintext)


def test_open_of_a_too_deep_plaintext_is_refused() -> None:
    # A validly authenticated envelope whose JSON is too deep for json.loads.
    depth = 100_000
    plaintext = ('{"token":' + "[" * depth + "]" * depth + "}").encode("utf-8")
    nonce = b"\x01" * secret_store.NONCE_BYTES
    cipher = AES.new(CURRENT._key, AES.MODE_GCM, nonce=nonce, mac_len=16)
    cipher.update(secret_store.aad("extension", 7, "auth_ref"))
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    envelope = {
        "key_version": 1,
        "nonce": secret_store._b64encode(nonce),
        "ciphertext": secret_store._b64encode(ciphertext),
        "tag": secret_store._b64encode(tag),
    }
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.open(CURRENT, "extension", 7, "auth_ref", envelope)


def test_cyclic_plaintext_is_refused_and_shared_subobject_accepted() -> None:
    cyclic: dict = {"token": "x"}
    cyclic["self"] = cyclic
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.seal(CURRENT, "extension", 7, "auth_ref", cyclic)

    # FALSE-REJECT CONTROL: a shared, non-cyclic value is plain JSON.
    shared = ["a", "b"]
    plaintext = {"one": shared, "two": shared}
    envelope = secret_store.seal(CURRENT, "extension", 7, "auth_ref", plaintext)
    assert secret_store.open(CURRENT, "extension", 7, "auth_ref", envelope) == {
        "one": ["a", "b"],
        "two": ["a", "b"],
    }

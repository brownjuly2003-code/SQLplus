"""S2c1: keyring (D10), the AES-256-GCM envelope codec and the version rule.

Plain unit tests, no PostgreSQL. The DB CHECK, the locks and the CLI against
real rows live in test_secrets_rotate_s2c1.py.
"""

from __future__ import annotations

import base64
import json

import pytest
from conftest import SENTINEL_SECRET_KEY
from Cryptodome.Cipher import AES

from sqlplus import reset_tokens
from sqlplus import secrets as secret_store
from sqlplus.config import (
    SECRET_KEY_VERSION_VAR,
    SettingsError,
    load_settings,
)
from sqlplus.keys import decode_master_key, hkdf_sha256, parse_key_version

MASTER = decode_master_key(SENTINEL_SECRET_KEY)
assert MASTER is not None
# Another valid D7 key: 43 characters, canonical because the last is "A".
OTHER_KEY = "s2c1-other-key-sentinel" + "A" * 20
OTHER_MASTER = decode_master_key(OTHER_KEY)
assert OTHER_MASTER is not None
PASSWORD = "s2c1-password-sentinel"
AUTH = {"token": "s2c1-auth-sentinel", "scheme": "bearer"}
KEYRING = secret_store.Keyring(MASTER, 1)
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def sealed_connection(row_id: int = 7) -> dict:
    return secret_store.seal(
        KEYRING, "connection", row_id, "secret_payload", {"password": PASSWORD}
    )


def flip_bit(value: str) -> str:
    raw = bytearray(unb64(value))
    raw[0] ^= 0x01
    return b64(bytes(raw))


def non_canonical(value: str) -> str:
    """Same decoded bytes, but a padding bit of the last character set."""
    index = ALPHABET.index(value[-1])
    assert index & 0x01 == 0
    return value[:-1] + ALPHABET[index | 0x01]


def assert_refused(envelope: object, *, keyring=KEYRING, row_id: int = 7) -> None:
    with pytest.raises(secret_store.SecretsUnavailable) as caught:
        secret_store.open(keyring, "connection", row_id, "secret_payload", envelope)
    text = str(caught.value) + repr(caught.value)
    sentinels = [SENTINEL_SECRET_KEY, OTHER_KEY, PASSWORD, "sqlplus:v1:"]
    if isinstance(envelope, dict):
        sentinels += [
            str(envelope.get(key))
            for key in ("nonce", "ciphertext", "tag")
            if isinstance(envelope.get(key), str) and envelope.get(key)
        ]
    for sentinel in sentinels:
        assert sentinel not in text
    assert text.startswith("the secret store is unavailable")


# --- Keyring (decision D10) ------------------------------------------------------


def test_envelope_key_is_hkdf_of_master_with_its_own_info() -> None:
    derived = hkdf_sha256(MASTER, b"sqlplus:v1:secret-envelope")
    assert secret_store.ENVELOPE_INFO == b"sqlplus:v1:secret-envelope"
    assert KEYRING._key == derived
    assert derived != MASTER
    assert derived != hkdf_sha256(MASTER, reset_tokens.RESET_INFO)
    assert len(derived) == 32


def test_keyring_repr_has_no_key() -> None:
    text = repr(KEYRING) + str(KEYRING)
    assert text == "Keyring(version=1)" * 2
    assert SENTINEL_SECRET_KEY not in text


def test_keyring_from_settings_uses_key_and_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(SECRET_KEY_VERSION_VAR, "5")
    keyring = secret_store.Keyring.from_settings(load_settings())
    assert keyring.version == 5
    assert keyring._key == KEYRING._key


# --- Codec -------------------------------------------------------------------------


def test_round_trip_connection_and_extension() -> None:
    envelope = sealed_connection()
    assert set(envelope) == {"key_version", "nonce", "ciphertext", "tag"}
    assert type(envelope["key_version"]) is int and envelope["key_version"] == 1
    for key in ("nonce", "ciphertext", "tag"):
        assert b64(unb64(envelope[key])) == envelope[key]
        assert "=" not in envelope[key]
    assert len(unb64(envelope["nonce"])) == 12
    assert len(unb64(envelope["tag"])) == 16
    assert PASSWORD not in json.dumps(envelope)
    assert secret_store.open(KEYRING, "connection", 7, "secret_payload", envelope) == {
        "password": PASSWORD
    }

    ext = secret_store.seal(KEYRING, "extension", 3, "auth_ref", AUTH)
    assert secret_store.open(KEYRING, "extension", 3, "auth_ref", ext) == AUTH


def test_independent_decrypt_proves_key_aad_and_plaintext_format() -> None:
    envelope = sealed_connection(42)
    cipher = AES.new(
        hkdf_sha256(MASTER, b"sqlplus:v1:secret-envelope"),
        AES.MODE_GCM,
        nonce=unb64(envelope["nonce"]),
        mac_len=16,
    )
    cipher.update(b"sqlplus:v1:connection:42:secret_payload")
    plaintext = cipher.decrypt_and_verify(
        unb64(envelope["ciphertext"]), unb64(envelope["tag"])
    )
    assert json.loads(plaintext.decode("utf-8")) == {"password": PASSWORD}


def test_non_ascii_password_round_trips() -> None:
    value = {"password": "пароль-🙂-s2c1"}
    envelope = secret_store.seal(KEYRING, "connection", 1, "secret_payload", value)
    assert secret_store.open(KEYRING, "connection", 1, "secret_payload", envelope) == (
        value
    )


def test_thousand_nonces_are_unique() -> None:
    nonces = {sealed_connection()["nonce"] for _ in range(1000)}
    assert len(nonces) == 1000


@pytest.mark.parametrize(
    ("table", "row_id", "column"),
    [
        ("connection", 8, "secret_payload"),
        ("extension", 7, "auth_ref"),
        ("extension", 7, "secret_payload"),
        ("connection", 7, "auth_ref"),
    ],
    ids=["other_row", "other_table", "other_table_same_column", "other_column"],
)
def test_aad_binds_table_row_and_column(table: str, row_id: int, column: str) -> None:
    envelope = sealed_connection(7)
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.open(KEYRING, table, row_id, column, envelope)


def _tampered() -> dict[str, object]:
    envelope = sealed_connection()
    return {
        "bad_tag": {**envelope, "tag": flip_bit(envelope["tag"])},
        "flipped_ciphertext": {
            **envelope,
            "ciphertext": flip_bit(envelope["ciphertext"]),
        },
        "other_nonce": {**envelope, "nonce": flip_bit(envelope["nonce"])},
    }


@pytest.mark.parametrize("case", ["bad_tag", "flipped_ciphertext", "other_nonce"])
def test_tampered_envelope_is_refused(case: str) -> None:
    assert_refused(_tampered()[case])


def test_wrong_key_and_wrong_version_are_refused() -> None:
    envelope = sealed_connection()
    assert_refused(envelope, keyring=secret_store.Keyring(OTHER_MASTER, 1))
    # Same key, other active version: refused before any crypto.
    assert_refused(envelope, keyring=secret_store.Keyring(MASTER, 2))
    foreign = secret_store.seal(
        secret_store.Keyring(MASTER, 2), "connection", 7, "secret_payload", {}
    )
    assert_refused(foreign)


def _malformed() -> dict[str, object]:
    env = sealed_connection()
    without_tag = {key: value for key, value in env.items() if key != "tag"}
    nonce = unb64(env["nonce"])
    tag = unb64(env["tag"])
    return {
        "extra_key": {**env, "extra": 1},
        "missing_key": without_tag,
        "version_0": {**env, "key_version": 0},
        "version_-1": {**env, "key_version": -1},
        "version_string": {**env, "key_version": "1"},
        "version_true": {**env, "key_version": True},
        "version_float": {**env, "key_version": 1.5},
        "version_float_integral": {**env, "key_version": 1.0},
        "version_null": {**env, "key_version": None},
        "padded_tag": {**env, "tag": env["tag"] + "=="},
        "padded_nonce": {**env, "nonce": env["nonce"] + "="},
        "non_canonical_tag": {**env, "tag": non_canonical(env["tag"])},
        "standard_alphabet": {
            **env,
            "tag": base64.b64encode(b"\xfb\xff" * 8).rstrip(b"=").decode(),
        },
        "nonce_11": {**env, "nonce": b64(nonce[:11])},
        "nonce_13": {**env, "nonce": b64(nonce + b"\x00")},
        "tag_15": {**env, "tag": b64(tag[:15])},
        "tag_17": {**env, "tag": b64(tag + b"\x00")},
        "empty_ciphertext": {**env, "ciphertext": ""},
        "ciphertext_length_1_mod_4": {**env, "ciphertext": "AAAAA"},
        "nonce_not_string": {**env, "nonce": 12},
        "list": [env],
        "null": None,
        "string": json.dumps(env),
    }


@pytest.mark.parametrize("case", sorted(_malformed()))
def test_malformed_shape_is_refused(case: str) -> None:
    assert_refused(_malformed()[case])


def test_valid_envelope_passes_the_same_checks() -> None:
    """FALSE-REJECT CONTROL for the malformed-shape parser."""
    for row_id in range(1, 50):
        envelope = sealed_connection(row_id)
        assert secret_store.envelope_version(envelope) == 1
        assert secret_store.open(
            KEYRING, "connection", row_id, "secret_payload", envelope
        ) == {"password": PASSWORD}


@pytest.mark.parametrize(
    "plaintext",
    [{"password": "a\ud800b"}, {"password": float("nan")}, ["password"], "x"],
    ids=["lone_surrogate", "nan", "list", "string"],
)
def test_seal_refuses_what_is_not_a_contract_json_object(plaintext: object) -> None:
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.seal(KEYRING, "connection", 1, "secret_payload", plaintext)


@pytest.mark.parametrize(
    ("table", "row_id", "column"),
    [
        ("connection", 0, "secret_payload"),
        ("connection", True, "secret_payload"),
        ("connection:1", 1, "secret_payload"),
        ("connection", 1, "x:y"),
    ],
    ids=["row_0", "row_bool", "table_colon", "column_colon"],
)
def test_aad_parts_are_validated(table: str, row_id: object, column: str) -> None:
    with pytest.raises(secret_store.SecretsUnavailable):
        secret_store.seal(KEYRING, table, row_id, column, {"password": PASSWORD})


# --- Version rule: SQLPLUS_SECRET_KEY_VERSION and --new-key-version ---------------

MALFORMED_VERSIONS = [
    "0",
    "-1",
    "01",
    "+1",
    "1.0",
    " 1",
    "1 ",
    "1\n",
    "2147483648",
    "abc",
    "2_0",
    "１",
    "1e3",
]


@pytest.mark.parametrize("value", MALFORMED_VERSIONS)
def test_malformed_version_is_refused_by_the_validator(value: str) -> None:
    assert parse_key_version(value) is None


@pytest.mark.parametrize("value", MALFORMED_VERSIONS)
def test_malformed_version_setting_names_the_variable_not_the_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    monkeypatch.setenv(SECRET_KEY_VERSION_VAR, value)
    with pytest.raises(SettingsError) as caught:
        load_settings()
    message = str(caught.value)
    assert caught.value.variable == SECRET_KEY_VERSION_VAR
    assert message.startswith(SECRET_KEY_VERSION_VAR + " must be")
    assert value not in message.removeprefix(SECRET_KEY_VERSION_VAR)
    err = capsys.readouterr().err
    assert err == message + "\n"
    assert SENTINEL_SECRET_KEY not in err


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 1), ("", 1), ("1", 1), ("2", 2), ("2147483647", 2147483647)],
    ids=["unset", "empty", "one", "two", "max"],
)
def test_false_reject_control_valid_versions(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: int
) -> None:
    if value is None:
        monkeypatch.delenv(SECRET_KEY_VERSION_VAR, raising=False)
    else:
        monkeypatch.setenv(SECRET_KEY_VERSION_VAR, value)
    if value:
        assert parse_key_version(value) == expected
    assert load_settings().secret_key_version == expected

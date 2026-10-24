"""S12: authenticated ciphertext still must decode to a contract JSON object."""

from __future__ import annotations

import base64
import json
from secrets import token_bytes

import pytest
from conftest import SENTINEL_SECRET_KEY
from Cryptodome.Cipher import AES
from sqlplus import secrets as secret_store
from sqlplus.keys import decode_master_key, hkdf_sha256

MASTER = decode_master_key(SENTINEL_SECRET_KEY)
assert MASTER is not None
KEYRING = secret_store.Keyring(MASTER, 1)
SENTINEL = "s12-private-plaintext"


def authenticated_envelope(plaintext: bytes) -> dict:
    # Independent producer: do not use seal(), whose validation rejects these bytes.
    cipher = AES.new(
        hkdf_sha256(MASTER, secret_store.ENVELOPE_INFO),
        AES.MODE_GCM,
        nonce=token_bytes(12),
        mac_len=16,
    )
    cipher.update(b"sqlplus:v1:connection:7:secret_payload")
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    return {
        "key_version": 1,
        **{
            name: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
            for name, value in (
                ("nonce", cipher.nonce),
                ("ciphertext", ciphertext),
                ("tag", tag),
            )
        },
    }


@pytest.mark.parametrize(
    "plaintext",
    [
        b'{"password":"first","password":"s12-private-plaintext"}',
        b'{"auth":{"token":"first","token":"s12-private-plaintext"}}',
        b'{"password":"s12-private-plaintext", "n":NaN}',
        b'{"password":"s12-private-plaintext", "n":Infinity}',
        b'{"password":"s12-private-plaintext", "n":-Infinity}',
        b'{"password":"s12-private-plaintext", "n":1e999}',
        b'{"password":"s12-private-plaintext", "n":-1e999}',
        b'{"password":"s12-private-plaintext\\u0000"}',
        b'{"password":"s12-private-plaintext\\ud800"}',
        b'{"password":"s12-private-plaintext\\udfff"}',
        b'{"nested":[{"bad\\u0000":"s12-private-plaintext"}]}',
        b'{"password":"s12-private-plaintext\xff"}',
    ],
)
def test_authenticated_noncontract_plaintext_is_refused(plaintext, capsys):
    envelope = authenticated_envelope(plaintext)
    with pytest.raises(secret_store.SecretsUnavailable) as caught:
        secret_store.open(KEYRING, "connection", 7, "secret_payload", envelope)
    assert str(caught.value) == "the secret store is unavailable"
    captured = capsys.readouterr()
    diagnostic = repr(caught.value) + captured.out + captured.err
    for value in (SENTINEL, SENTINEL_SECRET_KEY, *envelope.values()):
        if isinstance(value, str):
            assert value not in diagnostic


@pytest.mark.parametrize(
    "plaintext",
    [
        b"{}",
        b'{"password":"unicode-\\ud83d\\ude42","n":1e100}',
        b'{"nested":[null,true,false,0,-1,1.5,{"key":"value"}]}',
    ],
)
def test_independent_valid_plaintext_is_accepted(plaintext):
    envelope = authenticated_envelope(plaintext)
    assert secret_store.open(
        KEYRING, "connection", 7, "secret_payload", envelope
    ) == json.loads(plaintext)

"""S2b3 unit tests: master key format (D7), HKDF-SHA256, reset token shape.

No PostgreSQL. RFC 5869 test vector for HKDF; parse/verify bounds of the
reset token (docs/specs/auth.md) and the FALSE-REJECT controls for the
valid reference forms.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import datetime, timedelta, timezone

import pytest
from conftest import SENTINEL_SECRET_KEY

from sqlplus import reset_tokens
from sqlplus.keys import decode_master_key, hkdf_sha256

VALID_KEY = SENTINEL_SECRET_KEY
B64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
T0 = datetime(2026, 9, 23, 12, 0, 0, tzinfo=timezone.utc)
PCA = datetime(2026, 9, 20, 8, 30, 15, 123456, tzinfo=timezone.utc)
HASH = "$argon2id$v=19$m=8,t=1,p=1$c2FsdHNhbHQ$aGFzaGhhc2hoYXNoaGFzaA"


def non_canonical(key: str) -> str:
    """The same 32 bytes with non-zero padding bits in the final character."""
    last = B64URL.index(key[-1])
    return key[:-1] + B64URL[last ^ 1]


# --- Decision D7: the master key format -------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "",
        "A" * 42,
        "A" * 44,
        "A" * 43 + "=",
        "A" * 42 + "+",
        "A" * 42 + "/",
        "A" * 42 + "=",
        "s2a1-sentinel-key",
        " " + "A" * 42,
        "A" * 21 + "é" + "A" * 21,
        non_canonical(VALID_KEY),
    ],
)
def test_malformed_master_key_is_rejected(value: str) -> None:
    assert decode_master_key(value) is None


def test_valid_master_key_decodes_to_32_bytes() -> None:
    # FALSE-REJECT CONTROL: the canonical 43-character form is accepted and
    # round-trips.
    raw = decode_master_key(VALID_KEY)
    assert raw is not None and len(raw) == 32
    assert base64.urlsafe_b64encode(raw).rstrip(b"=").decode() == VALID_KEY


# --- HKDF-SHA256 (RFC 5869) --------------------------------------------------


def test_hkdf_sha256_rfc5869_test_case_3() -> None:
    # RFC 5869, test case 3: SHA-256, zero-length salt and info.
    okm = hkdf_sha256(b"\x0b" * 22, b"", 42)
    assert okm == bytes.fromhex(
        "8da4e775a563c18f715f802a063c5a31"
        "b8a11f5c5ee1879ec3454e5f3c738d2d"
        "9d201395faa4b61a96c8"
    )


def test_hkdf_sha256_length_and_info_domain_separation() -> None:
    master = decode_master_key(VALID_KEY)
    assert master is not None
    assert len(hkdf_sha256(master, b"sqlplus:v1:reset-token")) == 32
    assert len(hkdf_sha256(master, b"sqlplus:v1:reset-token", 64)) == 64
    # A different info string derives a different key.
    assert hkdf_sha256(master, b"sqlplus:v1:reset-token") != hkdf_sha256(
        master, b"sqlplus:v1:list-cursor"
    )
    with pytest.raises(ValueError):
        hkdf_sha256(master, b"info", 0)
    with pytest.raises(ValueError):
        hkdf_sha256(master, b"info", 255 * 32 + 1)


# --- Reset token shape -------------------------------------------------------


def test_lifetime_constants_match_the_contract() -> None:
    assert reset_tokens.DEFAULT_LIFETIME_S == 900
    assert reset_tokens.MIN_LIFETIME_S == 60
    assert reset_tokens.MAX_LIFETIME_S == 86400


def valid_token(user_id: int = 7, lifetime_s: int = 900, epoch: int = 0) -> str:
    master = decode_master_key(VALID_KEY)
    assert master is not None
    exp = reset_tokens.unix_micros(T0) // 1_000_000 + lifetime_s
    return reset_tokens.issue(
        master, user_id, exp, reset_tokens.unix_micros(PCA), HASH, reset_epoch=epoch
    )


def test_issue_then_parse_round_trip() -> None:
    # FALSE-REJECT CONTROL: the issued form parses back exactly.
    token = valid_token(user_id=9223372036854775807, lifetime_s=86400)
    parsed = reset_tokens.parse(token)
    assert parsed is not None
    assert parsed.user_id == 9223372036854775807
    assert parsed.mac == token.rsplit(".", 1)[1]
    assert len(parsed.mac) == 43
    assert parsed.exp_unix == reset_tokens.unix_micros(T0) // 1_000_000 + 86400


@pytest.mark.parametrize(
    "token",
    [
        "",
        ".",
        "7",
        "7.900",
        "7.900.A" * 5,
        "7.900." + "A" * 42,
        "7.900." + "A" * 44,
        "7.900." + "A" * 42 + "+",
        "a.900." + "A" * 43,
        "7.x." + "A" * 43,
        "7.900.9." + "A" * 43,
        "0.900." + "A" * 43,
        "9223372036854775808.900." + "A" * 43,
        " 7.900." + "A" * 43,
        "7.900." + "A" * 43 + "\n",
        "A" * 200,
        "A" * 97,
    ],
)
def test_malformed_token_shape_is_rejected_without_hmac(token: str) -> None:
    assert reset_tokens.parse(token) is None


@pytest.mark.parametrize(
    "token",
    ["007.900.", "7.0900.", "07.900.", "007.0900.", "00.900.", "7.00."],
)
def test_leading_zero_segments_are_rejected(token: str) -> None:
    # Canonical decimals: one token has exactly one spelling.
    assert reset_tokens.parse(token + "A" * 43) is None


def test_canonical_decimals_parse() -> None:
    # FALSE-REJECT CONTROL: canonical forms, including the widest ones.
    for token, user_id, exp in (
        ("7.900.", 7, 900),
        ("10.1000000000.", 10, 1000000000),
        ("9223372036854775807.999999999999.", 9223372036854775807, 999999999999),
    ):
        parsed = reset_tokens.parse(token + "A" * 43)
        assert parsed is not None
        assert (parsed.user_id, parsed.exp_unix) == (user_id, exp)


# --- Verify: expiry, MAC, current password_changed_at ------------------------


def _verify(token: str, *, now=T0, pca=PCA, key=VALID_KEY, hash_=HASH, epoch=0) -> bool:
    master = decode_master_key(key)
    assert master is not None
    parsed = reset_tokens.parse(token)
    assert parsed is not None
    return reset_tokens.verify(master, parsed, now, pca, hash_, reset_epoch=epoch)


def test_verify_accepts_issued_token_before_expiry() -> None:
    assert _verify(valid_token(lifetime_s=60), now=T0 + timedelta(seconds=59))


def test_verify_rejects_at_and_after_expiry() -> None:
    token = valid_token(lifetime_s=60)
    assert not _verify(token, now=T0 + timedelta(seconds=60))
    assert not _verify(token, now=T0 + timedelta(days=400))


def test_verify_rejects_changed_password_changed_at() -> None:
    # The MAC is recomputed from the current row, so a later change of the
    # row invalidates an unchanged token.
    assert not _verify(valid_token(), pca=PCA + timedelta(microseconds=1))


def test_verify_rejects_same_timestamp_with_other_hash() -> None:
    # Decision D13: two password writes that read the same clock value still
    # store different fresh-salted hashes, and the old link dies.
    other = HASH[:-1] + ("B" if HASH[-1] != "B" else "C")
    assert _verify(valid_token())
    assert not _verify(valid_token(), hash_=other)


def _documented_mac(user_id: str, exp: str, suffix: str, version: str = "v2") -> str:
    master = decode_master_key(VALID_KEY)
    assert master is not None
    hash_hex = hashlib.sha256(HASH.encode("utf-8")).hexdigest()
    message = (
        f"sqlplus:{version}:reset:{user_id}:{exp}:{reset_tokens.unix_micros(PCA)}"
        f":{hash_hex}{suffix}"
    )
    key = hkdf_sha256(master, b"sqlplus:v1:reset-token")
    digest = hmac.new(key, message.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def test_mac_message_binds_hex_sha256_of_hash_and_epoch() -> None:
    # The documented message, recomputed independently of the module.
    user_id, exp, mac = valid_token(epoch=3).split(".")
    assert _documented_mac(user_id, exp, ":3") == mac


def test_verify_rejects_another_reset_epoch() -> None:
    # S12-AUTH-02: a deactivation or a revoke-all raises the epoch, and the
    # links of the earlier generation die.
    assert _verify(valid_token(epoch=2), epoch=2)
    assert not _verify(valid_token(epoch=2), epoch=3)
    assert not _verify(valid_token(), epoch=1)


def test_verify_rejects_a_v1_link() -> None:
    # A link minted before S12-AUTH-02 had no epoch in its message.
    user_id, exp, _mac = valid_token().split(".")
    old = f"{user_id}.{exp}.{_documented_mac(user_id, exp, '', version='v1')}"
    assert not _verify(old)


def test_verify_rejects_other_key_user_and_tampered_mac() -> None:
    token = valid_token(user_id=7)
    # A different canonical key (bit 2 of the final character is significant).
    other_key = VALID_KEY[:-1] + B64URL[B64URL.index(VALID_KEY[-1]) ^ 4]
    assert decode_master_key(other_key) is not None
    assert decode_master_key(other_key) != decode_master_key(VALID_KEY)
    assert not _verify(token, key=other_key)
    user_id, exp, mac = token.split(".")
    assert not _verify(f"8.{exp}.{mac}")
    flipped = B64URL[(B64URL.index(mac[0]) + 1) % 64]
    assert not _verify(f"{user_id}.{exp}.{flipped + mac[1:]}")


def test_unix_micros_is_exact_integer_arithmetic() -> None:
    assert reset_tokens.unix_micros(PCA) == 1789893015123456
    assert reset_tokens.unix_micros(datetime(1970, 1, 1, tzinfo=timezone.utc)) == 0
    aware_local = PCA.astimezone(timezone(timedelta(hours=5)))
    assert reset_tokens.unix_micros(aware_local) == reset_tokens.unix_micros(PCA)

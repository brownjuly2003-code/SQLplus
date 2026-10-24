"""One-time password reset tokens (docs/API.md «Users»; specs/auth.md).

Token: `<user_id>.<exp>.<mac>` where `exp` is Unix seconds and `mac` is the
unpadded base64url HMAC-SHA256 of
`sqlplus:v2:reset:<user_id>:<exp>:<password_changed_at microseconds>:<hash hex>:<reset_epoch>`
under `K_reset = HKDF-SHA256(master key, info=sqlplus:v1:reset-token)`, where
`<hash hex>` is the lower-case hex SHA-256 of the UTF-8 `password_hash`
(decision D13). Neither `password_changed_at`, the hash nor `reset_epoch` is in
the token: verification recomputes the MAC from the current row, so a
successful reset or password change invalidates every earlier link without a
new control-plane table. Every password write stores a fresh-salted Argon2id
hash, so this holds even when two writes read the same clock value. A
deactivation and `sqlplus sessions revoke-all` raise `reset_epoch`, so their
earlier links stay dead after a reactivation (S12-AUTH-02; v1 messages had no
epoch). The hash never leaves the process.

The decimals are canonical (no leading zero), so one token has one spelling.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlplus.keys import hkdf_sha256

RESET_INFO = b"sqlplus:v1:reset-token"
MAC_MESSAGE_PREFIX = "sqlplus:v2:reset"
# A decimal user_id is at most 19 digits, a Unix-seconds `exp` at most 12;
# with the separators and the 43-character MAC anything longer is malformed
# before any HMAC work.
MAX_TOKEN_CHARS = 96
BIGINT_MAX = 9223372036854775807
# ResetLinkRequest semantics (docs/API.md «Users»).
DEFAULT_LIFETIME_S = 900
MIN_LIFETIME_S = 60
MAX_LIFETIME_S = 86400

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TOKEN_RE = re.compile(r"([1-9][0-9]{0,18})\.([1-9][0-9]{0,11})\.([A-Za-z0-9_-]{43})")


def unix_micros(moment: datetime) -> int:
    """Microseconds since the Unix epoch, exact integer arithmetic."""
    delta = moment.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


@dataclass(frozen=True)
class ResetToken:
    user_id: int
    exp_unix: int
    mac: str


def parse(token: str) -> ResetToken | None:
    """Shape only: bounded, no HMAC, no database."""
    if len(token) > MAX_TOKEN_CHARS:
        return None
    match = _TOKEN_RE.fullmatch(token)
    if match is None:
        return None
    user_id = int(match[1])
    if not 1 <= user_id <= BIGINT_MAX:
        return None
    return ResetToken(user_id, int(match[2]), match[3])


def _mac(
    key: bytes,
    user_id: int,
    exp_unix: int,
    pca_micros: int,
    password_hash: str,
    reset_epoch: int,
) -> str:
    hash_hex = hashlib.sha256(password_hash.encode("utf-8")).hexdigest()
    message = (
        f"{MAC_MESSAGE_PREFIX}:{user_id}:{exp_unix}:{pca_micros}:{hash_hex}"
        f":{reset_epoch}"
    ).encode("ascii")
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def issue(
    master: bytes,
    user_id: int,
    exp_unix: int,
    pca_micros: int,
    password_hash: str,
    *,
    reset_epoch: int,
) -> str:
    """A token for the row as it stands now; the MAC key is HKDF-derived."""
    mac = _mac(
        hkdf_sha256(master, RESET_INFO),
        user_id,
        exp_unix,
        pca_micros,
        password_hash,
        reset_epoch,
    )
    return f"{user_id}.{exp_unix}.{mac}"


def verify(
    master: bytes,
    token: ResetToken,
    now: datetime,
    password_changed_at: datetime,
    password_hash: str,
    *,
    reset_epoch: int,
) -> bool:
    """Expiry against `now` and the MAC over the row's current state.

    `now` must be the clock reading taken after the user row was locked, in
    the same transaction as the decision (lock-then-clock). A token is valid
    strictly before its `exp`.
    """
    if unix_micros(now) >= token.exp_unix * 1_000_000:
        return False
    expected = _mac(
        hkdf_sha256(master, RESET_INFO),
        token.user_id,
        token.exp_unix,
        unix_micros(password_changed_at),
        password_hash,
        reset_epoch,
    )
    return hmac.compare_digest(expected, token.mac)

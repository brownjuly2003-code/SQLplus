"""Master key format (decision D7) and HKDF-SHA256 (RFC 5869).

`SQLPLUS_SECRET_KEY` is exactly 32 bytes as canonical unpadded base64url
(43 characters). HKDF uses only the stdlib `hmac`; S2c reuses it for the
secret-envelope key and the list-cursor key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re

KEY_CHARS = 43
KEY_BYTES = 32
SHA256_BYTES = hashlib.sha256().digest_size
_B64URL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
MAX_KEY_VERSION = 2_147_483_647
# `[0-9]`, not `\d`: `\d` also matches non-ASCII digits that int() accepts.
_KEY_VERSION_RE = re.compile(r"[1-9][0-9]{0,9}")


def decode_master_key(value: str) -> bytes | None:
    """The 32 master bytes of a canonical unpadded base64url value, else None.

    Canonical means the padding bits of the final character are zero, so
    re-encoding the bytes reproduces the same 43 characters. A wrong length,
    a character outside the base64url alphabet, `=` padding or a non-canonical
    final character all fail.
    """
    if len(value) != KEY_CHARS or not _B64URL.issuperset(value):
        return None
    try:
        raw = base64.urlsafe_b64decode(value + "=")
    except (ValueError, base64.binascii.Error):
        return None
    if len(raw) != KEY_BYTES:
        return None
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != value:
        return None
    return raw


def parse_key_version(value: str) -> int | None:
    """A canonical key version 1..2147483647, else None (decision D10).

    Canonical means ASCII decimal digits only: no sign, spaces, leading
    zeros or `_` separators, all of which int() would accept. One rule for
    `SQLPLUS_SECRET_KEY_VERSION` and `secrets rotate --new-key-version`.
    """
    if _KEY_VERSION_RE.fullmatch(value) is None:
        return None
    version = int(value)
    return version if version <= MAX_KEY_VERSION else None


def hkdf_sha256(master: bytes, info: bytes, length: int = 32) -> bytes:
    """HKDF-SHA256 (RFC 5869) with the zero salt of HashLen bytes."""
    if not 1 <= length <= 255 * SHA256_BYTES:
        raise ValueError("length must be in 1..255*32 bytes")
    # Extract (§2.2): an omitted salt is HashLen zero bytes.
    prk = hmac.new(b"\x00" * SHA256_BYTES, master, hashlib.sha256).digest()
    # Expand (§2.3): T(i) = HMAC(PRK, T(i-1) | info | i), counter from 1.
    okm = bytearray()
    block = b""
    counter = 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes((counter,)), hashlib.sha256).digest()
        okm += block
        counter += 1
    return bytes(okm[:length])

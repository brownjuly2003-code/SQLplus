"""Keyring and the versioned AES-256-GCM secret envelope (decisions D9, D10).

One codec for `connection.secret_payload` (local_aead) and
`extension.auth_ref` (docs/DATA_MODEL.md «Секреты и ротация»). The AEAD key
is HKDF-SHA256 of the master key, never the master itself. Every failure is
`SecretsUnavailable` with one fixed text: no envelope part, key, AAD or
plaintext ever reaches a message. Callers map it to 503
`service_unavailable` with `details.message_key=secrets.unavailable`.
"""

from __future__ import annotations

import base64
import json
import math
import re
from secrets import token_bytes
from typing import Any

from Cryptodome.Cipher import AES
from psycopg.pq import TransactionStatus

from sqlplus.keys import MAX_KEY_VERSION, decode_master_key, hkdf_sha256
from sqlplus.strict_json import is_contract_text, parse_strict_json

ENVELOPE_INFO = b"sqlplus:v1:secret-envelope"
MESSAGE_KEY = "secrets.unavailable"
NONCE_BYTES = 12
TAG_BYTES = 16
ENVELOPE_KEYS = frozenset(("key_version", "nonce", "ciphertext", "tag"))
# The one maintenance lock of secrets: ASCII "sqlp_sec" as a signed bigint.
# API writes take it shared per transaction; `secrets rotate` exclusive.
MAINTENANCE_LOCK_KEY = 8318549216623551843
# Where an envelope may live: (table, column).
LOCATIONS = frozenset((("connection", "secret_payload"), ("extension", "auth_ref")))
_IDENTIFIER_RE = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_B64URL_RE = re.compile(r"[A-Za-z0-9_-]*")
_UNAVAILABLE = "the secret store is unavailable"

# Any local envelope whose version differs from the active one.
_STALE_SQL = (
    "SELECT EXISTS (SELECT 1 FROM connection"
    " WHERE secret_provider = 'local_aead'"
    " AND secret_payload -> 'key_version' <> to_jsonb(%(version)s::integer))"
    " OR EXISTS (SELECT 1 FROM extension WHERE auth_ref IS NOT NULL"
    " AND auth_ref -> 'key_version' <> to_jsonb(%(version)s::integer))"
)


class SecretsUnavailable(Exception):
    """Any keyring or envelope failure; the text is always the same."""

    def __init__(self) -> None:
        super().__init__(_UNAVAILABLE)


class Keyring:
    """The active envelope key and its version. repr never shows the key."""

    __slots__ = ("_key", "version")

    def __init__(self, master: bytes, version: int) -> None:
        if len(master) != 32 or not _is_version(version):
            raise SecretsUnavailable
        self._key = hkdf_sha256(master, ENVELOPE_INFO)
        self.version = version

    @classmethod
    def from_encoded(cls, encoded_master: str, version: int) -> Keyring:
        master = decode_master_key(encoded_master)
        if master is None:
            raise SecretsUnavailable
        return cls(master, version)

    @classmethod
    def from_settings(cls, settings: Any) -> Keyring:
        return cls.from_encoded(
            settings.secret_key.get_secret_value(), settings.secret_key_version
        )

    def __repr__(self) -> str:
        return f"Keyring(version={self.version})"


def _is_version(value: object) -> bool:
    # bool is an int subclass; JSON true must never pass as version 1.
    return type(value) is int and 1 <= value <= MAX_KEY_VERSION


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: object) -> bytes:
    """Canonical unpadded base64url: re-encoding reproduces the input."""
    if type(value) is not str or _B64URL_RE.fullmatch(value) is None:
        raise SecretsUnavailable
    if len(value) % 4 == 1:
        raise SecretsUnavailable
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError:
        raise SecretsUnavailable from None
    if _b64encode(raw) != value:
        raise SecretsUnavailable
    return raw


def aad(table: str, row_id: int, column: str) -> bytes:
    """`sqlplus:v1:<table>:<row_id>:<column>` as UTF-8."""
    if (
        type(table) is not str
        or type(column) is not str
        or _IDENTIFIER_RE.fullmatch(table) is None
        or _IDENTIFIER_RE.fullmatch(column) is None
        or type(row_id) is not int
        or row_id < 1
    ):
        raise SecretsUnavailable
    return f"sqlplus:v1:{table}:{row_id}:{column}".encode("utf-8")


def _contract_json(value: object) -> bool:
    """Every text is contract text and every leaf a JSON scalar.

    Iterative with an explicit stack: no nesting depth reaches the recursion
    limit. A container met again on its own path is a cycle and refused.
    """
    on_path: set[int] = set()
    done: set[int] = set()
    stack: list[tuple[object, bool]] = [(value, False)]
    while stack:
        item, leaving = stack.pop()
        if leaving:
            on_path.discard(id(item))
            done.add(id(item))
            continue
        if isinstance(item, str):
            if not is_contract_text(item):
                return False
            continue
        if isinstance(item, (dict, list)):
            if id(item) in done:
                continue
            if id(item) in on_path:
                return False
            on_path.add(id(item))
            stack.append((item, True))
            if isinstance(item, dict):
                for key, child in item.items():
                    if not isinstance(key, str) or not is_contract_text(key):
                        return False
                    stack.append((child, False))
            else:
                stack.extend((child, False) for child in item)
            continue
        if not (item is None or isinstance(item, (bool, int, float))):
            return False
        if isinstance(item, float) and not math.isfinite(item):
            return False
    return True


def seal(
    keyring: Keyring,
    table: str,
    row_id: int,
    column: str,
    plaintext_json: dict[str, Any],
) -> dict[str, Any]:
    """Encrypt a JSON object for one row and column with a fresh nonce."""
    associated = aad(table, row_id, column)
    if not isinstance(plaintext_json, dict) or not _contract_json(plaintext_json):
        raise SecretsUnavailable
    try:
        plaintext = json.dumps(
            plaintext_json, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError):
        raise SecretsUnavailable from None
    nonce = token_bytes(NONCE_BYTES)
    cipher = AES.new(keyring._key, AES.MODE_GCM, nonce=nonce, mac_len=TAG_BYTES)
    cipher.update(associated)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    return {
        "key_version": keyring.version,
        "nonce": _b64encode(nonce),
        "ciphertext": _b64encode(ciphertext),
        "tag": _b64encode(tag),
    }


def envelope_version(envelope: object) -> int:
    """The `key_version` of a well-formed envelope; parse only, no crypto."""
    return _parse(envelope)[0]


def _parse(envelope: object) -> tuple[int, bytes, bytes, bytes]:
    if type(envelope) is not dict or set(envelope) != ENVELOPE_KEYS:
        raise SecretsUnavailable
    version = envelope["key_version"]
    if not _is_version(version):
        raise SecretsUnavailable
    nonce = _b64decode(envelope["nonce"])
    ciphertext = _b64decode(envelope["ciphertext"])
    tag = _b64decode(envelope["tag"])
    if len(nonce) != NONCE_BYTES or len(tag) != TAG_BYTES or not ciphertext:
        raise SecretsUnavailable
    return version, nonce, ciphertext, tag


def open(
    keyring: Keyring,
    table: str,
    row_id: int,
    column: str,
    envelope: object,
) -> dict[str, Any]:
    """Strictly parse, then authenticate and decrypt one row's envelope."""
    associated = aad(table, row_id, column)
    version, nonce, ciphertext, tag = _parse(envelope)
    if version != keyring.version:
        raise SecretsUnavailable
    cipher = AES.new(keyring._key, AES.MODE_GCM, nonce=nonce, mac_len=TAG_BYTES)
    cipher.update(associated)
    try:
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        value = parse_strict_json(plaintext)
    except (RecursionError, TypeError, ValueError):
        # MAC check failure, invalid UTF-8 and invalid JSON are ValueErrors.
        raise SecretsUnavailable from None
    if not _contract_json(value):
        raise SecretsUnavailable
    return value


# --- Writing envelopes from the API (S2c3 connections, S10 extensions) ------


def _location(table: str, column: str) -> None:
    if (table, column) not in LOCATIONS:
        raise SecretsUnavailable


async def lock_for_write(conn: Any, keyring: Keyring) -> None:
    """Shared maintenance lock, then refuse a stale or foreign keyring.

    Runs in the caller's assist transaction, at READ COMMITTED only. After a
    rotation a process still on the old keyring sees stored envelopes of
    another version and writes nothing. Under REPEATABLE READ or SERIALIZABLE
    the stale query would read a snapshot taken before the rotation, so any
    other isolation level is refused the same way.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock_shared(%(key)s)", {"key": MAINTENANCE_LOCK_KEY}
    )
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        # Outside a transaction the lock would be released at once.
        raise RuntimeError("lock_for_write must run inside a transaction")
    cursor = await conn.execute("SELECT current_setting('transaction_isolation')")
    row = await cursor.fetchone()
    if row is None or row[0] != "read committed":
        raise SecretsUnavailable
    # A fresh READ COMMITTED snapshot, taken after the lock was granted.
    cursor = await conn.execute(_STALE_SQL, {"version": keyring.version})
    row = await cursor.fetchone()
    if row is None or row[0]:
        raise SecretsUnavailable


async def envelope_for_row(
    conn: Any,
    keyring: Keyring,
    table: str,
    row_id: int,
    column: str,
    plaintext_json: dict[str, Any],
) -> dict[str, Any]:
    """The envelope for an existing row (patch), under the write lock."""
    _location(table, column)
    await lock_for_write(conn, keyring)
    return seal(keyring, table, row_id, column, plaintext_json)


async def envelope_for_new_row(
    conn: Any,
    keyring: Keyring,
    table: str,
    column: str,
    plaintext_json: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    """Reserve the next identity value and seal for it, under the write lock.

    The caller inserts the row with this id and `OVERRIDING SYSTEM VALUE` in
    the same transaction; a rolled-back reservation leaves a sequence gap.
    """
    _location(table, column)
    await lock_for_write(conn, keyring)
    cursor = await conn.execute(
        "SELECT nextval(pg_get_serial_sequence(%(table)s, 'id'))", {"table": table}
    )
    row = await cursor.fetchone()
    if row is None or row[0] is None:
        raise SecretsUnavailable
    row_id = int(row[0])
    return row_id, seal(keyring, table, row_id, column, plaintext_json)

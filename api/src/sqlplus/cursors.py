"""Shared opaque keyset cursors for paginated metadata lists (D11)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any, cast

from sqlplus.keys import hkdf_sha256
from sqlplus.strict_json import is_contract_text

CURSOR_INFO = b"sqlplus:v1:list-cursor"
FORMAT_VERSION = 1
_B64URL_RE = re.compile(r"[A-Za-z0-9_-]+")


class CursorInvalid(ValueError):
    """A malformed, forged, foreign, or filter-mismatched cursor."""


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: object) -> bytes:
    if type(value) is not str or _B64URL_RE.fullmatch(value) is None:
        raise CursorInvalid
    if len(value) % 4 == 1:
        raise CursorInvalid
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError:
        raise CursorInvalid from None
    if _b64encode(decoded) != value:
        raise CursorInvalid
    return decoded


def _json(value: object) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise CursorInvalid from None


def _filters_hash(filters: dict[str, object]) -> str:
    return _b64encode(hashlib.sha256(_json(filters)).digest())


def _key(master_key: bytes) -> bytes:
    if type(master_key) is not bytes or len(master_key) != 32:
        raise CursorInvalid
    return hkdf_sha256(master_key, CURSOR_INFO)


def encode(
    master_key: bytes,
    endpoint: str,
    filters: dict[str, object],
    last_sort_key: tuple[str, int] | tuple[str, str, int],
) -> str:
    """Return D11's canonical signed cursor for one endpoint/filter set."""
    if (
        type(endpoint) is not str
        or not is_contract_text(endpoint)
        or type(last_sort_key) is not tuple
        or len(last_sort_key) not in (2, 3)
        or any(
            type(part) is not str or not is_contract_text(part)
            for part in last_sort_key[:-1]
        )
        or type(last_sort_key[-1]) is not int
        or last_sort_key[-1] < 1
    ):
        raise CursorInvalid
    payload = _json(
        {
            "v": FORMAT_VERSION,
            "e": endpoint,
            "f": _filters_hash(filters),
            "k": last_sort_key,
        }
    )
    signature = hmac.new(_key(master_key), payload, hashlib.sha256).digest()
    return f"{_b64encode(payload)}.{_b64encode(signature)}"


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CursorInvalid
        result[key] = value
    return result


def decode(
    master_key: bytes,
    endpoint: str,
    filters: dict[str, object],
    value: object,
    *,
    key_parts: int = 2,
) -> tuple[str, int] | tuple[str, str, int]:
    """Verify and parse a D11 cursor, or raise ``CursorInvalid``."""
    if type(value) is not str or value.count(".") != 1:
        raise CursorInvalid
    encoded_payload, encoded_signature = value.split(".")
    payload = _b64decode(encoded_payload)
    signature = _b64decode(encoded_signature)
    expected = hmac.new(_key(master_key), payload, hashlib.sha256).digest()
    if len(signature) != len(expected) or not hmac.compare_digest(signature, expected):
        raise CursorInvalid
    try:
        decoded = json.loads(
            payload.decode("utf-8"), object_pairs_hook=_no_duplicate_keys
        )
    except (UnicodeDecodeError, json.JSONDecodeError, CursorInvalid):
        raise CursorInvalid from None
    if type(decoded) is not dict or set(decoded) != {"v", "e", "f", "k"}:
        raise CursorInvalid
    last_sort_key = decoded["k"]
    if (
        type(decoded["v"]) is not int
        or decoded["v"] != FORMAT_VERSION
        or type(decoded["e"]) is not str
        or decoded["e"] != endpoint
        or type(decoded["f"]) is not str
        or not hmac.compare_digest(decoded["f"], _filters_hash(filters))
        or type(last_sort_key) is not list
        or key_parts not in (2, 3)
        or len(last_sort_key) != key_parts
        or any(
            type(part) is not str or not is_contract_text(part)
            for part in last_sort_key[:-1]
        )
        or type(last_sort_key[-1]) is not int
        or last_sort_key[-1] < 1
        or _json(decoded) != payload
    ):
        raise CursorInvalid
    return cast(tuple[str, int] | tuple[str, str, int], tuple(last_sort_key))

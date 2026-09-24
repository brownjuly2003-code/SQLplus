"""Strict JSON request bodies (docs/API.md «Base path и представления»).

No FastAPI body parameter: it would answer 422 and add HTTPValidationError
to OpenAPI. Every failure is the same 400 `invalid_request` envelope; the
rejected input is never echoed.
"""

from __future__ import annotations

import json
from typing import Any, NoReturn, TypeVar

from fastapi import Request
from pydantic import BaseModel, ValidationError

from sqlplus.app import api_error

JSON_MEDIA = "application/json"
# docs/API.md «Base path и представления»: one cap for every strict JSON
# body; a larger body is 400 and the remainder is not read.
MAX_BODY_BYTES = 1024 * 1024

M = TypeVar("M", bound=BaseModel)


class _Invalid(Exception):
    pass


def _invalid() -> NoReturn:
    raise api_error(400)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _Invalid
        result[key] = value
    return result


def _reject_constant(_name: str) -> NoReturn:
    # NaN, Infinity, -Infinity are not JSON.
    raise _Invalid


def is_contract_text(value: str) -> bool:
    """The one text rule for HTTP bodies and the operator CLI.

    Lone surrogates survive json.loads (and POSIX argv with undecodable
    bytes) but break UTF-8 encoding downstream (argon2, psycopg);
    PostgreSQL text rejects U+0000.
    """
    if "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _check_text(value: str) -> None:
    if not is_contract_text(value):
        raise _Invalid


def _check_strings(value: object) -> None:
    if isinstance(value, str):
        _check_text(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_text(key)
            _check_strings(item)
    elif isinstance(value, list):
        for item in value:
            _check_strings(item)


def _media_type(request: Request) -> str:
    raw = request.headers.get("content-type", "")
    return raw.split(";", 1)[0].strip().lower()


def parse_strict_json(raw: bytes) -> dict[str, Any]:
    """Decode strict UTF-8 JSON object; raise ValueError on any violation."""
    try:
        text = raw.decode("utf-8")
        if text.startswith("\ufeff"):
            raise _Invalid
        data = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
        if not isinstance(data, dict):
            raise _Invalid
        _check_strings(data)
    except (_Invalid, ValueError, RecursionError):
        raise ValueError("invalid JSON body") from None
    return data


async def read_strict_body(request: Request, model: type[M]) -> M:
    """Parse the request body into `model` or raise 400 invalid_request."""
    if _media_type(request) != JSON_MEDIA:
        _invalid()
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            _invalid()
        chunks.append(chunk)
    try:
        data = parse_strict_json(b"".join(chunks))
    except ValueError:
        _invalid()
    try:
        return model.model_validate(data)
    except ValidationError:
        _invalid()

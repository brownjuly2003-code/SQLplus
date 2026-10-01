"""Path identifier convertors and the 501 stub factory.

Identifier rules are docs/API.md §Идентификаторы и время. They are Starlette
path convertors: a value that breaks its rule does not match the route, so
the request takes the unknown-route path (404 not_found), never 400/422.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from starlette.convertors import Convertor, register_url_convertor

from sqlplus.app import error_envelope
from sqlplus.schemas import error_responses

BIGINT_MAX = "9223372036854775807"


def _decimal_at_most(limit: str) -> str:
    """Regex for decimals of exactly len(limit) digits, no leading zero, <= limit."""
    alternatives: list[str] = []
    for index, char in enumerate(limit):
        low = 1 if index == 0 else 0
        digit = int(char)
        if digit > low:
            rest = len(limit) - index - 1
            tail = f"[0-9]{{{rest}}}" if rest else ""
            alternatives.append(f"{limit[:index]}[{low}-{digit - 1}]{tail}")
    alternatives.append(limit)
    return "|".join(alternatives)


# Positive PostgreSQL bigint, base-10, no sign, no leading zero.
BIGINT_REGEX = f"[1-9][0-9]{{0,{len(BIGINT_MAX) - 2}}}|{_decimal_at_most(BIGINT_MAX)}"
SLUG_REGEX = "[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
TRACE_ID_REGEX = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
KIND_REGEX = "[a-z][a-z0-9_-]{0,31}"


class _IdentifierConvertor(Convertor[str]):
    """Match-only convertor: the value stays the wire string."""

    def __init__(self, regex: str) -> None:
        self.regex = f"(?:{regex})"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


_RULES = {
    "sqlplus_slug": SLUG_REGEX,
    "sqlplus_bigint": BIGINT_REGEX,
    "sqlplus_trace_id": TRACE_ID_REGEX,
    "sqlplus_kind": KIND_REGEX,
}
for _name, _regex in _RULES.items():
    register_url_convertor(_name, _IdentifierConvertor(_regex))

# Path parameter name -> convertor. An unlisted name is a programming error.
PARAM_CONVERTORS = {
    "slug": "sqlplus_slug",
    "revision_id": "sqlplus_bigint",
    "user_id": "sqlplus_bigint",
    "connection_id": "sqlplus_bigint",
    "extension_id": "sqlplus_bigint",
    "trace_id": "sqlplus_trace_id",
    "kind": "sqlplus_kind",
}
_PARAM_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class Op:
    """One docs/API.md index row: success status and error statuses."""

    method: str
    path: str
    success: int
    errors: tuple[int, ...]
    request_model: type[BaseModel] | None = None
    success_model: type[BaseModel] | None = None


async def not_implemented(request: Request) -> Response:
    """Scaffolding answer until the owning slice implements the endpoint."""
    return error_envelope(
        request,
        status_code=501,
        error_class="not_implemented",
        message="Эндпоинт ещё не реализован",
        details={"message_key": "http.not_implemented"},
    )


def _path_parameters(path: str) -> list[dict[str, object]]:
    return [
        {
            "name": name,
            "in": "path",
            "required": True,
            "schema": {"type": "string", "pattern": f"^(?:{_RULES[conv]})$"},
        }
        for name in _PARAM_RE.findall(path)
        for conv in (PARAM_CONVERTORS[name],)
    ]


def stub_router(
    tag: str,
    operations: list[Op],
    handlers: Mapping[tuple[str, str], Callable[..., Any]] | None = None,
) -> APIRouter:
    """Routes for API.md rows; OpenAPI declares exactly the row's statuses.

    A row without an entry in `handlers` answers 501. Every handler, stub or
    real, declares no query/header/cookie/body parameter (only Request and
    Request-only dependencies), so FastAPI neither validates the request nor
    adds a 422 response.
    """
    handlers = handlers or {}
    unknown = set(handlers) - {(op.method, op.path) for op in operations}
    if unknown:
        raise ValueError(f"handlers for rows outside the router: {sorted(unknown)}")
    router = APIRouter(tags=[tag])
    for op in operations:
        extra: dict[str, Any] = {}
        if "{" in op.path:
            extra["parameters"] = _path_parameters(op.path)
        if op.request_model is not None:
            extra["requestBody"] = {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": op.request_model.model_json_schema(
                            ref_template="#/components/schemas/{model}"
                        )
                    }
                },
            }
        responses = error_responses(op.errors)
        if op.success_model is not None:
            responses[op.success] = {"model": op.success_model}
        router.add_api_route(
            _PARAM_RE.sub(lambda m: f"{{{m[1]}:{PARAM_CONVERTORS[m[1]]}}}", op.path),
            handlers.get((op.method, op.path), not_implemented),
            methods=[op.method],
            status_code=op.success,
            response_model=None,
            responses=responses,
            openapi_extra=extra or None,
        )
    return router

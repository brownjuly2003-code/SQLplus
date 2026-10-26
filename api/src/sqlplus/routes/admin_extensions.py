"""Admin-only extension registry; credentials are always write-only."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import Depends, Request, Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from sqlplus import cursors
from sqlplus.app import ApiError, UTF8JSONResponse, api_error, service_unavailable
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.secrets import (
    Keyring,
    SecretsUnavailable,
    envelope_for_new_row,
    envelope_for_row,
    lock_for_write,
)
from sqlplus.sessions import Principal, require_role
from sqlplus.strict_json import read_strict_body


class BearerAuth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: Literal["bearer"]
    token: str

    @field_validator("token")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("invalid bearer token")
        return value


class ExtensionFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    base_url: str
    enabled: bool = False
    auth: BearerAuth | None = None

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 256:
            raise ValueError("invalid name")
        return value

    @field_validator("base_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")) or any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value
        ):
            raise ValueError("invalid URL")
        parsed = urlsplit(value)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "\\" in parsed.netloc
        ):
            raise ValueError("invalid URL")
        # Access validates nonnumeric and out-of-range ports.
        _ = parsed.port
        return value


class CreateExtensionRequest(ExtensionFields):
    kind: Literal["nl"]


class PatchExtensionRequest(ExtensionFields):
    name: str = ""
    base_url: str = ""

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_fields_set:
            raise ValueError("empty patch")
        return self


class ExtensionAdmin(BaseModel):
    extension_id: str
    kind: Literal["nl"]
    name: str
    base_url: str
    enabled: bool
    auth_configured: bool


class ExtensionAdminPage(BaseModel):
    items: list[ExtensionAdmin]
    next_cursor: str | None


_SELECT = "id, kind, name, base_url, enabled, auth_ref IS NOT NULL, lower(name)"
_ENDPOINT = "admin.extensions"
Admin = Annotated[Principal, Depends(require_role("admin"))]


def _dto(row: tuple) -> dict:
    return dict(
        zip(
            ("extension_id", "kind", "name", "base_url", "enabled", "auth_configured"),
            (str(row[0]), *row[1:6]),
            strict=True,
        )
    )


def _conflict() -> ApiError:
    return ApiError(409, "conflict", "Конфликт", "resource.conflict")


# Review 2026-10-24, finding 8: the stored token never follows a row to a new
# origin; the PATCH that moves it names a new token or clears it.
_AUTH_REQUIRED = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "extension.auth_required",
)
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str | None, int | None] | None:
    """Scheme, host and effective port; None when a stored URL does not parse."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = _DEFAULT_PORTS.get(parsed.scheme)
    return parsed.scheme, parsed.hostname, port


async def list_extensions(request: Request, principal: Admin) -> Response:
    del principal
    query = request.query_params
    if any(
        key not in {"enabled", "limit", "cursor"} or len(query.getlist(key)) != 1
        for key in query
    ):
        raise api_error(400)
    enabled = query.get("enabled")
    if enabled is not None and enabled not in {"true", "false"}:
        raise api_error(400)
    raw = query.get("limit", "50")
    significant = raw.lstrip("0") or "0"
    if (
        not raw.isascii()
        or not raw.isdecimal()
        or len(significant) > 3
        or not 1 <= int(significant) <= 100
    ):
        raise api_error(400)
    limit = int(significant)
    filters = {"enabled": enabled}
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise service_unavailable()
    clauses = []
    params: dict[str, object] = {"limit": limit + 1}
    if enabled is not None:
        clauses.append("enabled=%(enabled)s")
        params["enabled"] = enabled == "true"
    if "cursor" in query:
        try:
            kind, name, identifier = cursors.decode(
                master, _ENDPOINT, filters, query["cursor"], key_parts=3
            )
        except cursors.CursorInvalid:
            raise api_error(400) from None
        clauses.append("(kind, lower(name), id) > (%(kind)s, %(name)s, %(id)s)")
        params.update(kind=kind, name=name, id=identifier)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    async with assist_connection(request.app.state.assist_pool) as conn:
        result = await conn.execute(
            f"SELECT {_SELECT} FROM extension{where} ORDER BY kind, lower(name), id LIMIT %(limit)s",
            params,
        )
        rows = await result.fetchall()
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            master, _ENDPOINT, filters, (last[1], last[6], last[0])
        )
    return UTF8JSONResponse(
        {"items": [_dto(row) for row in page], "next_cursor": next_cursor}
    )


async def get_extension(request: Request, principal: Admin) -> Response:
    del principal
    async with assist_connection(request.app.state.assist_pool) as conn:
        result = await conn.execute(
            f"SELECT {_SELECT} FROM extension WHERE id=%s",
            (int(request.path_params["extension_id"]),),
        )
        row = await result.fetchone()
    if row is None:
        raise api_error(404)
    return UTF8JSONResponse(_dto(row))


async def create_extension(request: Request, principal: Admin) -> Response:
    del principal
    body = await read_strict_body(request, CreateExtensionRequest)
    params = body.model_dump(exclude={"auth"})
    params["auth_ref"] = None
    try:
        async with (
            assist_connection(request.app.state.assist_pool) as conn,
            conn.transaction(),
        ):
            id_column, id_value, overriding = "", "", ""
            if body.auth is not None:
                identifier, envelope = await envelope_for_new_row(
                    conn,
                    Keyring.from_settings(request.app.state.settings),
                    "extension",
                    "auth_ref",
                    body.auth.model_dump(),
                )
                params.update(id=identifier, auth_ref=Jsonb(envelope))
                id_column, id_value, overriding = (
                    "id, ",
                    "%(id)s, ",
                    " OVERRIDING SYSTEM VALUE",
                )
            result = await conn.execute(
                f"INSERT INTO extension ({id_column}kind, name, base_url, enabled, auth_ref){overriding} "
                f"VALUES ({id_value}%(kind)s, %(name)s, %(base_url)s, %(enabled)s, %(auth_ref)s) RETURNING {_SELECT}",
                params,
            )
            row = await result.fetchone()
    except UniqueViolation:
        raise _conflict() from None
    except SecretsUnavailable:
        raise service_unavailable() from None
    return UTF8JSONResponse(_dto(row), status_code=201)


async def patch_extension(request: Request, principal: Admin) -> Response:
    del principal
    body = await read_strict_body(request, PatchExtensionRequest)
    identifier = int(request.path_params["extension_id"])
    changes = body.model_dump(exclude_unset=True)
    has_auth = "auth" in changes
    auth = changes.pop("auth", None)
    try:
        async with (
            assist_connection(request.app.state.assist_pool) as conn,
            conn.transaction(),
        ):
            # Match rotation's maintenance-before-row lock order, including clear.
            keyring = None
            if has_auth:
                keyring = Keyring.from_settings(request.app.state.settings)
                await lock_for_write(conn, keyring)
            result = await conn.execute(
                "SELECT base_url, auth_ref IS NOT NULL FROM extension"
                " WHERE id=%s FOR UPDATE",
                (identifier,),
            )
            stored = await result.fetchone()
            if stored is None:
                raise api_error(404)
            # Another path or query on the same origin keeps the token; a
            # stored URL that does not parse is another origin.
            moved = "base_url" in changes and _origin(stored[0]) != _origin(
                changes["base_url"]
            )
            if moved and stored[1] and not has_auth:
                raise ApiError(*_AUTH_REQUIRED)
            if has_auth:
                changes["auth_ref"] = (
                    None
                    if auth is None
                    else Jsonb(
                        await envelope_for_row(
                            conn, keyring, "extension", identifier, "auth_ref", auth
                        )
                    )
                )
            assignments = ", ".join(f"{key}=%({key})s" for key in changes)
            result = await conn.execute(
                f"UPDATE extension SET {assignments} WHERE id=%(id)s RETURNING {_SELECT}",
                {**changes, "id": identifier},
            )
            row = await result.fetchone()
    except UniqueViolation:
        raise _conflict() from None
    except SecretsUnavailable:
        raise service_unavailable() from None
    return UTF8JSONResponse(_dto(row))


async def delete_extension(request: Request, principal: Admin) -> Response:
    del principal
    identifier = int(request.path_params["extension_id"])
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        result = await conn.execute(
            "SELECT enabled FROM extension WHERE id=%s FOR UPDATE", (identifier,)
        )
        row = await result.fetchone()
        if row is None:
            raise api_error(404)
        if row[0]:
            raise _conflict()
        await conn.execute("DELETE FROM extension WHERE id=%s", (identifier,))
    return Response(status_code=204)

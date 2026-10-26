"""Admin endpoints (docs/API.md «Admin»)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, NoReturn
from urllib.parse import quote

from fastapi import Depends, Request, Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from sqlplus import cursors, reset_tokens, targets, users
from sqlplus.app import ApiError, UTF8JSONResponse, api_error, service_unavailable
from sqlplus.clock import rfc3339
from sqlplus.cursors import CursorInvalid
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.passwords import run_argon2, violates_password_policy
from sqlplus.routes.admin_extensions import (
    CreateExtensionRequest,
    ExtensionAdmin,
    ExtensionAdminPage,
    PatchExtensionRequest,
    create_extension,
    delete_extension,
    get_extension,
    list_extensions,
    patch_extension,
)
from sqlplus.routes.admin_runs import AdminRunPage, list_runs
from sqlplus.routes.base import BIGINT_REGEX, Op, stub_router
from sqlplus.routes.retention import PurgeRequest, PurgeResult, purge
from sqlplus.schemas import UserSelf
from sqlplus.secrets import (
    Keyring,
    SecretsUnavailable,
    envelope_for_new_row,
    envelope_for_row,
    lock_for_write,
)
from sqlplus.sessions import Principal, lock_active_session, require_role
from sqlplus.strict_json import is_contract_text, read_strict_body

ADMIN = "/api/v1/admin"
USER = f"{ADMIN}/users/{{user_id}}"
CONNECTION = f"{ADMIN}/connections/{{connection_id}}"
EXTENSION = f"{ADMIN}/extensions/{{extension_id}}"

_CONNECTION_ENDPOINT = "admin.connections"
_SSLMODES = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]
_BUDGET = dict[str, StrictInt]

# EXEC_PIPELINE.md §6.1–§6.2: connection budget limits apply to every
# profile. A single table prevents divergent validation in the handlers.
CONNECTION_BUDGET_CEILINGS = {
    "row_cap": 200_000,
    "byte_cap": 67_108_864,
    "cell_cap": 65_536,
    "timeout_ms": 60_000,
    "overall_timeout_ms": 120_000,
    "lock_timeout": 1_000,
    "idle_in_transaction_session_timeout": 65_000,
    "queue_timeout_ms": 10_000,
}

_CONNECTION_COLUMNS = (
    "id",
    "name",
    "host",
    "port",
    "dbname",
    "username",
    "sslmode",
    "secret_provider",
    "secret_payload",
    "default_budget",
    "max_concurrency",
    "is_active",
    "grant_audit",
)
_CONNECTION_SELECT = ", ".join(_CONNECTION_COLUMNS)
_CONFLICT = (409, "conflict", "Конфликт", "resource.conflict")
_SECRETS_UNAVAILABLE = (
    503,
    "service_unavailable",
    "Сервис временно недоступен",
    "secrets.unavailable",
)
_TARGET_CONNECTION = (503, "connection", "Подключение недоступно", "connection.failed")
_TARGET_TIMEOUT = (504, "timeout", "Время ожидания истекло", "connection.timeout")
# S12-TARGET-01: a remote host needs sslmode=verify-full. A write that would
# store anything else is refused; a stored row from before is not reached.
_TLS_REQUIRED_WRITE = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "connection.tls_required",
)
_TARGET_TLS_REQUIRED = (
    503,
    "connection",
    "Подключение недоступно",
    "connection.tls_required",
)
# S12-TARGET-06: the stored secret never follows a row to a new host or port.
_SECRET_REQUIRED_WRITE = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "connection.secret_required",
)
_ENDPOINT_FIELDS = ("host", "port")


class _ConnectionFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: StrictStr
    host: StrictStr
    port: Annotated[StrictInt, Field(ge=1, le=65_535)] = 5432
    dbname: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    username: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    sslmode: _SSLMODES = "prefer"
    default_budget: _BUDGET = Field(default_factory=dict)
    max_concurrency: Annotated[StrictInt, Field(ge=1, le=32)] = 4
    is_active: StrictBool = True

    @field_validator("name")
    @classmethod
    def _name_matches_ddl(cls, value: str) -> str:
        if not 1 <= len(value.strip(" ")) <= 256:
            raise ValueError("invalid connection name")
        return value

    @field_validator("host")
    @classmethod
    def _host_matches_ddl(cls, value: str) -> str:
        if not 1 <= len(value.strip(" ")) <= 255:
            raise ValueError("invalid connection host")
        return value

    @field_validator("default_budget")
    @classmethod
    def _budget_within_profile_ceiling(cls, value: _BUDGET) -> _BUDGET:
        for key, item in value.items():
            if (
                key not in CONNECTION_BUDGET_CEILINGS
                or type(item) is not int
                or item < 1
                or item > CONNECTION_BUDGET_CEILINGS[key]
            ):
                raise ValueError("invalid connection budget")
        return value


def _valid_secret(provider: str, secret: dict[str, str]) -> None:
    if provider == "local_aead":
        if set(secret) != {"password"} or secret.get("password") == "":
            raise ValueError("invalid local secret")
        return
    if provider == "env":
        env_var = secret.get("env_var")
        if set(secret) != {"env_var"} or not targets.env_var_allowed(env_var or ""):
            raise ValueError("invalid env secret")
        return
    raise ValueError("invalid secret provider")


class ConnectionWrite(_ConnectionFields):
    secret_provider: Literal["local_aead", "env"]
    secret: dict[str, StrictStr]

    @model_validator(mode="after")
    def _secret_matches_provider(self) -> ConnectionWrite:
        _valid_secret(self.secret_provider, self.secret)
        return self


class PatchConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: StrictStr | None = None
    host: StrictStr | None = None
    port: Annotated[StrictInt, Field(ge=1, le=65_535)] | None = None
    dbname: Annotated[StrictStr, Field(min_length=1, max_length=128)] | None = None
    username: Annotated[StrictStr, Field(min_length=1, max_length=128)] | None = None
    sslmode: _SSLMODES | None = None
    default_budget: _BUDGET | None = None
    max_concurrency: Annotated[StrictInt, Field(ge=1, le=32)] | None = None
    is_active: StrictBool | None = None
    secret_provider: Literal["local_aead", "env"] | None = None
    secret: dict[str, StrictStr] | None = None

    @field_validator("name")
    @classmethod
    def _name_matches_ddl(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= len(value.strip(" ")) <= 256:
            raise ValueError("invalid connection name")
        return value

    @field_validator("host")
    @classmethod
    def _host_matches_ddl(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= len(value.strip(" ")) <= 255:
            raise ValueError("invalid connection host")
        return value

    @field_validator("default_budget")
    @classmethod
    def _budget_within_profile_ceiling(cls, value: _BUDGET | None) -> _BUDGET | None:
        if value is not None:
            return _ConnectionFields._budget_within_profile_ceiling(value)
        return value

    @model_validator(mode="after")
    def _patch_shape_is_complete(self) -> PatchConnectionRequest:
        fields = self.model_fields_set
        if not fields or any(getattr(self, field) is None for field in fields):
            raise ValueError("empty or null patch field")
        has_provider = "secret_provider" in fields
        has_secret = "secret" in fields
        if has_provider != has_secret:
            raise ValueError("incomplete secret update")
        if has_secret:
            assert self.secret_provider is not None and self.secret is not None
            _valid_secret(self.secret_provider, self.secret)
        return self


_ACL_ROLE = Literal["admin", "author", "viewer"]


class ConnectionAclEntry(BaseModel):
    """Strict wire form shared by the admin connection ACL endpoints."""

    model_config = ConfigDict(extra="forbid", strict=True)

    role: _ACL_ROLE | None
    user_id: StrictStr | None
    can_use: StrictBool

    @field_validator("user_id")
    @classmethod
    def _user_id_is_wire_bigint(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(f"(?:{BIGINT_REGEX})", value) is None:
            raise ValueError("invalid ACL user id")
        return value

    @model_validator(mode="after")
    def _one_principal(self) -> ConnectionAclEntry:
        if (self.role is None) == (self.user_id is None):
            raise ValueError("ACL entry needs exactly one principal")
        return self


class PutConnectionAclRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    entries: list[ConnectionAclEntry]

    @model_validator(mode="after")
    def _principals_are_unique(self) -> PutConnectionAclRequest:
        principals: set[tuple[str, str]] = set()
        for entry in self.entries:
            principal = (
                ("role", entry.role)
                if entry.role is not None
                else ("user_id", entry.user_id)
            )
            assert principal[1] is not None
            if principal in principals:
                raise ValueError("duplicate ACL principal")
            principals.add(principal)
        return self


def _connection_mapping(
    row: Any, columns: tuple[str, ...] = _CONNECTION_COLUMNS
) -> dict[str, object]:
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip(columns, row, strict=True))


def _json_object(value: object) -> dict[str, object]:
    # The DDL enforces object values. Copy before serializing a DTO.
    return dict(value) if isinstance(value, dict) else {}


def _connection_dto(row: Mapping[str, object]) -> dict[str, object]:
    """The explicit ConnectionAdmin allowlist; never expose secret storage."""
    return {
        "connection_id": str(row["id"]),
        "name": str(row["name"]),
        "host": str(row["host"]),
        "port": int(row["port"]),
        "dbname": str(row["dbname"]),
        "username": str(row["username"]),
        "sslmode": str(row["sslmode"]),
        "secret_provider": str(row["secret_provider"]),
        "secret_configured": True,
        "default_budget": _json_object(row["default_budget"]),
        "max_concurrency": int(row["max_concurrency"]),
        "is_active": bool(row["is_active"]),
        "grant_audit": _json_object(row["grant_audit"]),
    }


def _conflict() -> ApiError:
    return ApiError(*_CONFLICT)


def _secrets_unavailable() -> ApiError:
    return ApiError(*_SECRETS_UNAVAILABLE)


def _keyring(request: Request) -> Keyring:
    try:
        return Keyring.from_settings(request.app.state.settings)
    except SecretsUnavailable:
        raise _secrets_unavailable() from None


def _cursor_master(request: Request) -> bytes:
    master = decode_master_key(request.app.state.settings.secret_key.get_secret_value())
    if master is None:
        raise _secrets_unavailable()
    return master


def _raise_target_error(error: Exception) -> NoReturn:
    if isinstance(error, SecretsUnavailable):
        raise _secrets_unavailable() from None
    if isinstance(error, targets.TargetTimeout):
        raise ApiError(*_TARGET_TIMEOUT) from None
    if isinstance(error, targets.TargetTlsRequired):
        raise ApiError(*_TARGET_TLS_REQUIRED) from None
    if isinstance(error, targets.TargetConnectionFailed):
        raise ApiError(*_TARGET_CONNECTION) from None
    raise error


async def _fetch_connection(
    conn: Any, connection_id: int, *, lock: bool = False
) -> dict[str, object] | None:
    suffix = " FOR UPDATE" if lock else ""
    cursor = await conn.execute(
        f"SELECT {_CONNECTION_SELECT} FROM connection WHERE id = %(id)s{suffix}",
        {"id": connection_id},
    )
    row = await cursor.fetchone()
    return None if row is None else _connection_mapping(row)


async def _connection_acl_entries(
    conn: Any, connection_id: int
) -> list[dict[str, object]]:
    cursor = await conn.execute(
        "SELECT role, user_id, can_use FROM connection_acl "
        "WHERE connection_id = %(connection_id)s "
        "ORDER BY (role IS NULL), "
        "CASE role WHEN 'admin' THEN 0 WHEN 'author' THEN 1 WHEN 'viewer' THEN 2 "
        "ELSE 3 END, user_id",
        {"connection_id": connection_id},
    )
    return [
        {
            "role": row[0],
            "user_id": None if row[1] is None else str(row[1]),
            "can_use": bool(row[2]),
        }
        for row in await cursor.fetchall()
    ]


async def _validate_acl_users(conn: Any, entries: list[ConnectionAclEntry]) -> None:
    user_ids = {int(entry.user_id) for entry in entries if entry.user_id is not None}
    if not user_ids:
        return
    cursor = await conn.execute(
        "SELECT id FROM app_user WHERE id = ANY(%(user_ids)s)",
        {"user_ids": list(user_ids)},
    )
    found = {int(row[0]) for row in await cursor.fetchall()}
    if found != user_ids:
        raise api_error(400)


def _connection_acl_response(
    connection_id: int, entries: list[dict[str, object]]
) -> dict[str, object]:
    return {"connection_id": str(connection_id), "entries": entries}


async def _reserve_connection_id(conn: Any) -> int:
    cursor = await conn.execute(
        "SELECT nextval(pg_get_serial_sequence(%(table)s, 'id'))",
        {"table": "connection"},
    )
    row = await cursor.fetchone()
    if row is None or row[0] is None:
        raise SecretsUnavailable
    return int(row[0])


async def _payload_for_create(
    conn: Any, keyring: Keyring, body: ConnectionWrite
) -> tuple[int, dict[str, object]]:
    if body.secret_provider == "local_aead":
        row_id, envelope = await envelope_for_new_row(
            conn, keyring, "connection", "secret_payload", body.secret
        )
        return row_id, envelope
    # Env references are credential writes too: keep the shared maintenance
    # lock across both target contacts.
    await lock_for_write(conn, keyring)
    return await _reserve_connection_id(conn), {"env_var": body.secret["env_var"]}


def _target_row(
    row_id: int, body: ConnectionWrite, payload: dict[str, object]
) -> dict[str, object]:
    return {
        "id": row_id,
        "host": body.host,
        "port": body.port,
        "dbname": body.dbname,
        "username": body.username,
        "sslmode": body.sslmode,
        "secret_provider": body.secret_provider,
        "secret_payload": payload,
        "max_concurrency": body.max_concurrency,
        "is_active": body.is_active,
    }


def _single_query(request: Request, name: str) -> str | None:
    values = request.query_params.getlist(name)
    if len(values) > 1:
        raise api_error(400)
    return values[0] if values else None


def _list_query(
    request: Request, *, extra: frozenset[str] = frozenset()
) -> tuple[int, bool | None, str | None, str | None]:
    allowed = {"limit", "is_active", "search", "cursor"} | extra
    if any(key not in allowed for key in request.query_params):
        raise api_error(400)
    limit_raw = _single_query(request, "limit")
    if limit_raw is None:
        limit = 50
    elif not limit_raw.isascii() or not limit_raw.isdecimal():
        raise api_error(400)
    else:
        significant = limit_raw.lstrip("0") or "0"
        if len(significant) > 3:
            raise api_error(400)
        limit = int(significant)
    if not 1 <= limit <= 100:
        raise api_error(400)

    active_raw = _single_query(request, "is_active")
    if active_raw is None:
        is_active = None
    elif active_raw == "true":
        is_active = True
    elif active_raw == "false":
        is_active = False
    else:
        raise api_error(400)

    search = _single_query(request, "search")
    if search is not None and (
        not 1 <= len(search) <= 256 or not is_contract_text(search)
    ):
        raise api_error(400)
    cursor = _single_query(request, "cursor")
    if cursor is not None and not cursor:
        raise api_error(400)
    return limit, is_active, search, cursor


async def list_connections(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    limit, is_active, search, cursor_value = _list_query(request)
    filters: dict[str, object] = {"is_active": is_active, "search": search}
    cursor_key: tuple[str, int] | None = None
    if cursor_value is not None:
        try:
            cursor_key = cursors.decode(
                _cursor_master(request), _CONNECTION_ENDPOINT, filters, cursor_value
            )
        except CursorInvalid:
            raise api_error(400) from None

    clauses: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    if is_active is not None:
        clauses.append("is_active = %(is_active)s")
        params["is_active"] = is_active
    if search is not None:
        # strpos, not LIKE: '%' and '_' are literal search characters.
        clauses.append("strpos(lower(name), lower(%(search)s)) > 0")
        params["search"] = search
    if cursor_key is not None:
        clauses.append("(lower(name), id) > (%(cursor_name)s, %(cursor_id)s)")
        params["cursor_name"], params["cursor_id"] = cursor_key
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    async with assist_connection(request.app.state.assist_pool) as conn:
        cursor = await conn.execute(
            f"SELECT {_CONNECTION_SELECT}, lower(name) AS sort_name FROM connection"
            f"{where} ORDER BY lower(name), id LIMIT %(limit)s",
            params,
        )
        rows = [
            _connection_mapping(row, _CONNECTION_COLUMNS + ("sort_name",))
            for row in await cursor.fetchall()
        ]
    page = rows[:limit]
    next_cursor: str | None = None
    if len(rows) > limit:
        last = page[-1]
        try:
            next_cursor = cursors.encode(
                _cursor_master(request),
                _CONNECTION_ENDPOINT,
                filters,
                (str(last["sort_name"]), int(last["id"])),
            )
        except CursorInvalid:
            raise _secrets_unavailable() from None
    return UTF8JSONResponse(
        {"items": [_connection_dto(row) for row in page], "next_cursor": next_cursor}
    )


async def create_connection(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    body = await read_strict_body(request, ConnectionWrite)
    if not targets.tls_policy_allows(body.host, body.sslmode):
        raise ApiError(*_TLS_REQUIRED_WRITE)
    state = request.app.state
    created: dict[str, object] | None = None
    try:
        async with assist_connection(state.assist_pool) as conn, conn.transaction():
            duplicate = await conn.execute(
                "SELECT 1 FROM connection WHERE lower(name) = lower(%(name)s)",
                {"name": body.name},
            )
            if await duplicate.fetchone() is not None:
                raise _conflict()
            keyring = _keyring(request)
            row_id, payload = await _payload_for_create(conn, keyring, body)
            target_row = _target_row(row_id, body, payload)
            try:
                await targets.connection_test(
                    target_row,
                    keyring,
                    timeout_s=targets.TARGET_TEST_AUDIT_TIMEOUT_S,
                    counter=state.target_pools.connect_counter,
                    sslrootcert=state.settings.target_sslrootcert,
                )
                audit = await targets.grant_audit(
                    target_row,
                    keyring,
                    timeout_s=targets.TARGET_TEST_AUDIT_TIMEOUT_S,
                    counter=state.target_pools.connect_counter,
                    sslrootcert=state.settings.target_sslrootcert,
                )
            except (
                SecretsUnavailable,
                targets.TargetConnectionFailed,
                targets.TargetTimeout,
            ) as error:
                _raise_target_error(error)
            cursor = await conn.execute(
                f"INSERT INTO connection (id, name, host, port, dbname, username,"
                f" sslmode, secret_provider, secret_payload, default_budget,"
                f" max_concurrency, is_active, grant_audit) OVERRIDING SYSTEM VALUE"
                f" VALUES (%(id)s, %(name)s, %(host)s, %(port)s, %(dbname)s,"
                f" %(username)s, %(sslmode)s, %(secret_provider)s, %(secret_payload)s,"
                f" %(default_budget)s, %(max_concurrency)s, %(is_active)s,"
                f" %(grant_audit)s) RETURNING {_CONNECTION_SELECT}",
                {
                    "id": row_id,
                    "name": body.name,
                    "host": body.host,
                    "port": body.port,
                    "dbname": body.dbname,
                    "username": body.username,
                    "sslmode": body.sslmode,
                    "secret_provider": body.secret_provider,
                    "secret_payload": Jsonb(payload),
                    "default_budget": Jsonb(body.default_budget),
                    "max_concurrency": body.max_concurrency,
                    "is_active": body.is_active,
                    "grant_audit": Jsonb(audit),
                },
            )
            row = await cursor.fetchone()
            if row is None:
                raise api_error(500)
            created = _connection_mapping(row)
    except SecretsUnavailable:
        raise _secrets_unavailable() from None
    except UniqueViolation:
        raise _conflict() from None
    assert created is not None
    return UTF8JSONResponse(_connection_dto(created), status_code=201)


async def get_connection(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    connection_id = int(request.path_params["connection_id"])
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await _fetch_connection(conn, connection_id)
    if row is None:
        raise api_error(404)
    return UTF8JSONResponse(_connection_dto(row))


async def patch_connection(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    body = await read_strict_body(request, PatchConnectionRequest)
    connection_id = int(request.path_params["connection_id"])
    incoming = body.model_dump(exclude_unset=True)
    secret = incoming.pop("secret", None)
    has_secret = "secret_provider" in incoming
    keyring = _keyring(request) if has_secret else None
    state = request.app.state
    patched: dict[str, object] | None = None
    try:
        async with assist_connection(state.assist_pool) as conn, conn.transaction():
            # secrets rotate locks maintenance then rows; keep that order.
            if has_secret:
                assert keyring is not None and isinstance(secret, dict)
                await lock_for_write(conn, keyring)
            row = await _fetch_connection(conn, connection_id, lock=True)
            if row is None:
                raise api_error(404)
            # Only a write of host or sslmode is checked, so a stored row
            # from before S12-TARGET-01 can still be renamed or deactivated.
            if ("host" in incoming or "sslmode" in incoming) and not (
                targets.tls_policy_allows(
                    str(incoming.get("host", row["host"])),
                    str(incoming.get("sslmode", row["sslmode"])),
                )
            ):
                raise ApiError(*_TLS_REQUIRED_WRITE)
            # The stored endpoint sent again is no new endpoint.
            if not has_secret and any(
                field in incoming and incoming[field] != row[field]
                for field in _ENDPOINT_FIELDS
            ):
                raise ApiError(*_SECRET_REQUIRED_WRITE)
            if "name" in incoming:
                duplicate = await conn.execute(
                    "SELECT 1 FROM connection WHERE lower(name) = lower(%(name)s)"
                    " AND id <> %(id)s",
                    {"name": incoming["name"], "id": connection_id},
                )
                if await duplicate.fetchone() is not None:
                    raise _conflict()

            changes_target = any(
                field in incoming and incoming[field] != row[field]
                for field in ("host", "port", "dbname", "username", "sslmode")
            )
            assignments: list[str] = []
            params: dict[str, object] = {"id": connection_id}
            for field in (
                "name",
                "host",
                "port",
                "dbname",
                "username",
                "sslmode",
                "max_concurrency",
                "is_active",
            ):
                if field in incoming:
                    assignments.append(f"{field} = %({field})s")
                    params[field] = incoming[field]
            if "default_budget" in incoming:
                assignments.append("default_budget = %(default_budget)s")
                params["default_budget"] = Jsonb(incoming["default_budget"])
            if has_secret:
                assert keyring is not None and isinstance(secret, dict)
                provider = str(incoming["secret_provider"])
                if provider == "local_aead":
                    payload = await envelope_for_row(
                        conn,
                        keyring,
                        "connection",
                        connection_id,
                        "secret_payload",
                        secret,
                    )
                else:
                    payload = {"env_var": secret["env_var"]}
                assignments.extend(
                    (
                        "secret_provider = %(secret_provider)s",
                        "secret_payload = %(secret_payload)s",
                    )
                )
                params["secret_provider"] = provider
                params["secret_payload"] = Jsonb(payload)
                changes_target = True
            if changes_target:
                assignments.append("grant_audit = '{}'::jsonb")
            cursor = await conn.execute(
                f"UPDATE connection SET {', '.join(assignments)} WHERE id = %(id)s"
                f" RETURNING {_CONNECTION_SELECT}",
                params,
            )
            updated = await cursor.fetchone()
            if updated is None:
                raise api_error(404)
            patched = _connection_mapping(updated)
    except SecretsUnavailable:
        raise _secrets_unavailable() from None
    except UniqueViolation:
        raise _conflict() from None
    assert patched is not None
    # Commit precedes invalidation. This is required even for metadata-only PATCH.
    await state.target_pools.invalidate(connection_id)
    return UTF8JSONResponse(_connection_dto(patched))


async def get_connection_acl(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    connection_id = int(request.path_params["connection_id"])
    async with assist_connection(request.app.state.assist_pool) as conn:
        row = await _fetch_connection(conn, connection_id)
        if row is None:
            raise api_error(404)
        entries = await _connection_acl_entries(conn, connection_id)
    return UTF8JSONResponse(_connection_acl_response(connection_id, entries))


async def put_connection_acl(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    body = await read_strict_body(request, PutConnectionAclRequest)
    connection_id = int(request.path_params["connection_id"])
    entries: list[dict[str, object]] | None = None
    async with (
        assist_connection(request.app.state.assist_pool) as conn,
        conn.transaction(),
    ):
        row = await _fetch_connection(conn, connection_id, lock=True)
        if row is None:
            raise api_error(404)
        await _validate_acl_users(conn, body.entries)
        await conn.execute(
            "DELETE FROM connection_acl WHERE connection_id = %(connection_id)s",
            {"connection_id": connection_id},
        )
        for entry in body.entries:
            await conn.execute(
                "INSERT INTO connection_acl (connection_id, role, user_id, can_use) "
                "VALUES (%(connection_id)s, %(role)s, %(user_id)s, %(can_use)s)",
                {
                    "connection_id": connection_id,
                    "role": entry.role,
                    "user_id": None if entry.user_id is None else int(entry.user_id),
                    "can_use": entry.can_use,
                },
            )
        entries = await _connection_acl_entries(conn, connection_id)
    assert entries is not None
    return UTF8JSONResponse(_connection_acl_response(connection_id, entries))


async def test_connection(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    connection_id = int(request.path_params["connection_id"])
    state = request.app.state
    async with assist_connection(state.assist_pool) as conn:
        row = await _fetch_connection(conn, connection_id)
    if row is None:
        raise api_error(404)
    try:
        result = await targets.connection_test(
            row,
            _keyring(request),
            timeout_s=targets.TARGET_TEST_AUDIT_TIMEOUT_S,
            counter=state.target_pools.connect_counter,
            sslrootcert=state.settings.target_sslrootcert,
        )
    except (
        SecretsUnavailable,
        targets.TargetConnectionFailed,
        targets.TargetTimeout,
    ) as error:
        _raise_target_error(error)
    return UTF8JSONResponse(result)


async def audit_connection(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    connection_id = int(request.path_params["connection_id"])
    state = request.app.state
    audit: dict[str, object] | None = None
    async with assist_connection(state.assist_pool) as conn, conn.transaction():
        row = await _fetch_connection(conn, connection_id, lock=True)
        if row is None:
            raise api_error(404)
        try:
            audit = await targets.grant_audit(
                row,
                _keyring(request),
                timeout_s=targets.TARGET_TEST_AUDIT_TIMEOUT_S,
                counter=state.target_pools.connect_counter,
                sslrootcert=state.settings.target_sslrootcert,
            )
        except (
            SecretsUnavailable,
            targets.TargetConnectionFailed,
            targets.TargetTimeout,
        ) as error:
            _raise_target_error(error)
        await conn.execute(
            "UPDATE connection SET grant_audit = %(grant_audit)s WHERE id = %(id)s",
            {"grant_audit": Jsonb(audit), "id": connection_id},
        )
    assert audit is not None
    return UTF8JSONResponse(audit)


class AdminUser(UserSelf):
    is_active: bool
    failed_attempts: int
    locked_until: datetime | None
    password_changed_at: datetime
    created_at: datetime


class AdminUserPage(BaseModel):
    items: list[AdminUser]
    next_cursor: str | None


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    login: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    display_name: Annotated[StrictStr, Field(min_length=1, max_length=256)]
    role: Literal["admin", "author", "viewer"]
    temporary_password: StrictStr = Field(min_length=15, max_length=1024, repr=False)

    @field_validator("login", "display_name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not value.strip(" "):
            raise ValueError("invalid user name")
        return value

    @field_validator("login")
    @classmethod
    def _login(cls, value: str) -> str:
        if value != value.strip(" "):
            raise ValueError("invalid login")
        return value

    @field_validator("temporary_password")
    @classmethod
    def _password(cls, value: str) -> str:
        if violates_password_policy(value):
            raise ValueError("invalid password length")
        return value


class PatchUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    display_name: Annotated[StrictStr, Field(min_length=1, max_length=256)] | None = (
        None
    )
    role: Literal["admin", "author", "viewer"] | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def _nonempty(self) -> PatchUserRequest:
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("empty or null patch")
        if self.display_name is not None and not self.display_name.strip(" "):
            raise ValueError("empty display name")
        return self


class ResetLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expires_in_seconds: Annotated[StrictInt, Field(ge=60, le=86400)] = 900


class ResetLink(BaseModel):
    reset_url: str
    expires_at: datetime


def _user_dto(row: dict) -> dict:
    result = {key: value for key, value in row.items() if key in users.USER_COLUMNS}
    result["user_id"] = str(result.pop("id"))
    for key in ("locked_until", "password_changed_at", "created_at"):
        if result[key] is not None:
            result[key] = rfc3339(result[key])
    return result


async def list_users(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    limit, is_active, search, cursor_value = _list_query(
        request, extra=frozenset({"role"})
    )
    role = _single_query(request, "role")
    if role is not None and role not in {"admin", "author", "viewer"}:
        raise api_error(400)
    filters = {"role": role, "is_active": is_active, "search": search}
    clauses = []
    params: dict[str, object] = {"limit": limit + 1}
    for key, value in (("role", role), ("is_active", is_active)):
        if value is not None:
            clauses.append(f"{key} = %({key})s")
            params[key] = value
    if search is not None:
        clauses.append(
            "(strpos(lower(login), lower(%(search)s)) > 0 OR "
            "strpos(lower(display_name), lower(%(search)s)) > 0)"
        )
        params["search"] = search
    if cursor_value is not None:
        try:
            params["cursor_login"], params["cursor_id"] = cursors.decode(
                _cursor_master(request), "admin.users", filters, cursor_value
            )
        except CursorInvalid:
            raise api_error(400) from None
        clauses.append("(lower(login), id) > (%(cursor_login)s, %(cursor_id)s)")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    async with assist_connection(request.app.state.assist_pool) as conn:
        cursor = await conn.execute(
            f"SELECT {users.USER_SELECT}, lower(login) FROM app_user{where} "
            "ORDER BY lower(login), id LIMIT %(limit)s",
            params,
        )
        rows = [
            dict(zip((*users.USER_COLUMNS, "sort_login"), row, strict=True))
            for row in await cursor.fetchall()
        ]
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = cursors.encode(
            _cursor_master(request),
            "admin.users",
            filters,
            (last["sort_login"], last["id"]),
        )
    return UTF8JSONResponse(
        {"items": [_user_dto(row) for row in page], "next_cursor": next_cursor}
    )


async def create_user(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, CreateUserRequest)
    state = request.app.state
    encoded = await run_argon2(
        state.argon2_limiter, state.passwords.hash, body.temporary_password
    )
    try:
        async with assist_connection(state.assist_pool) as conn, conn.transaction():
            now = state.clock()
            cursor = await conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash, "
                "password_changed_at, created_at) VALUES (%s, %s, %s, %s, %s, %s) "
                f"RETURNING {users.USER_SELECT}",
                (body.login, body.display_name, body.role, encoded, now, now),
            )
            row = dict(zip(users.USER_COLUMNS, await cursor.fetchone(), strict=True))
    except UniqueViolation:
        raise _conflict() from None
    return UTF8JSONResponse(_user_dto(row), status_code=201)


async def patch_user(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    del principal
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, PatchUserRequest)
    state = request.app.state
    row = await users.change_user(
        state.assist_pool,
        state.clock,
        int(request.path_params["user_id"]),
        **body.model_dump(exclude_unset=True),
    )
    return UTF8JSONResponse(_user_dto(row))


async def user_reset_link(
    request: Request,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> Response:
    if request.query_params:
        raise api_error(400)
    body = await read_strict_body(request, ResetLinkRequest)
    state = request.app.state
    user_id = int(request.path_params["user_id"])
    async with assist_connection(state.assist_pool) as conn, conn.transaction():
        cursor = await conn.execute(
            "SELECT password_changed_at, password_hash, reset_epoch FROM app_user"
            " WHERE id=%s FOR UPDATE",
            (user_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            raise api_error(404)
        # A link is invisible once issued, so the issuing session must
        # still be live when it is minted: a request the guard accepted
        # before `sessions revoke-all` or a revocation of this session
        # committed mints nothing (S12-AUTH-02). User row, then session.
        now = await lock_active_session(
            conn, state.clock, principal.session_id, principal.csrf_hash
        )
        if state.settings.public_origin is None:
            raise service_unavailable()
        exp = reset_tokens.unix_micros(now) // 1_000_000 + body.expires_in_seconds
        token = reset_tokens.issue(
            _cursor_master(request),
            user_id,
            exp,
            reset_tokens.unix_micros(row[0]),
            row[1],
            reset_epoch=row[2],
        )
    return UTF8JSONResponse(
        {
            "reset_url": f"{state.settings.public_origin}/login#reset_token={quote(token, safe='')}",
            "expires_at": rfc3339(datetime.fromtimestamp(exp, tz=UTC)),
        },
        status_code=201,
    )


router = stub_router(
    "admin",
    [
        Op(
            "GET",
            f"{ADMIN}/users",
            200,
            (400, 401, 403, 503),
            success_model=AdminUserPage,
        ),
        Op(
            "POST",
            f"{ADMIN}/users",
            201,
            (400, 401, 403, 409, 503),
            CreateUserRequest,
            AdminUser,
        ),
        Op(
            "PATCH",
            USER,
            200,
            (400, 401, 403, 404, 409, 503),
            PatchUserRequest,
            AdminUser,
        ),
        Op(
            "POST",
            f"{USER}/reset-link",
            201,
            (400, 401, 403, 404, 503),
            ResetLinkRequest,
            ResetLink,
        ),
        Op("GET", f"{ADMIN}/connections", 200, (400, 401, 403, 503)),
        Op("POST", f"{ADMIN}/connections", 201, (400, 401, 403, 409, 503, 504)),
        Op("GET", CONNECTION, 200, (401, 403, 404, 503)),
        Op("PATCH", CONNECTION, 200, (400, 401, 403, 404, 409, 503)),
        Op("POST", f"{CONNECTION}/test", 200, (401, 403, 404, 503, 504)),
        Op("POST", f"{CONNECTION}/grant-audit", 200, (401, 403, 404, 503, 504)),
        Op("GET", f"{CONNECTION}/acl", 200, (401, 403, 404, 503)),
        Op("PUT", f"{CONNECTION}/acl", 200, (400, 401, 403, 404, 503)),
        Op(
            "GET",
            f"{ADMIN}/runs",
            200,
            (400, 401, 403, 503),
            success_model=AdminRunPage,
        ),
        Op(
            "GET",
            f"{ADMIN}/extensions",
            200,
            (400, 401, 403, 503),
            success_model=ExtensionAdminPage,
        ),
        Op(
            "POST",
            f"{ADMIN}/extensions",
            201,
            (400, 401, 403, 409, 503),
            CreateExtensionRequest,
            ExtensionAdmin,
        ),
        Op("GET", EXTENSION, 200, (401, 403, 404, 503), success_model=ExtensionAdmin),
        Op(
            "PATCH",
            EXTENSION,
            200,
            (400, 401, 403, 404, 409, 503),
            PatchExtensionRequest,
            ExtensionAdmin,
        ),
        Op("DELETE", EXTENSION, 204, (401, 403, 404, 409, 503)),
        Op(
            "POST",
            f"{ADMIN}/retention/purge",
            200,
            (400, 401, 403, 503),
            PurgeRequest,
            PurgeResult,
        ),
    ],
    handlers={
        ("GET", f"{ADMIN}/extensions"): list_extensions,
        ("POST", f"{ADMIN}/extensions"): create_extension,
        ("GET", EXTENSION): get_extension,
        ("PATCH", EXTENSION): patch_extension,
        ("DELETE", EXTENSION): delete_extension,
        ("POST", f"{ADMIN}/retention/purge"): purge,
        ("GET", f"{ADMIN}/runs"): list_runs,
        ("GET", f"{ADMIN}/users"): list_users,
        ("POST", f"{ADMIN}/users"): create_user,
        ("PATCH", USER): patch_user,
        ("POST", f"{USER}/reset-link"): user_reset_link,
        ("GET", f"{ADMIN}/connections"): list_connections,
        ("POST", f"{ADMIN}/connections"): create_connection,
        ("GET", CONNECTION): get_connection,
        ("PATCH", CONNECTION): patch_connection,
        ("POST", f"{CONNECTION}/test"): test_connection,
        ("POST", f"{CONNECTION}/grant-audit"): audit_connection,
        ("GET", f"{CONNECTION}/acl"): get_connection_acl,
        ("PUT", f"{CONNECTION}/acl"): put_connection_acl,
    },
)

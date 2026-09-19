"""Auth endpoints (docs/API.md «Auth»; docs/SECURITY.md §5.1–§5.3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from sqlplus.app import UTF8JSONResponse, api_error
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.passwords import run_argon2
from sqlplus.routes.base import Op, stub_router
from sqlplus.sessions import (
    ABSOLUTE_TTL,
    Principal,
    idle_deadline,
    lock_active_session,
    new_secret,
    presented_token,
    require_session,
    secret_hash,
    session_cookie_line,
)
from sqlplus.strict_json import read_strict_body

MAX_FAILED_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=15)
# Argon2 DoS cap; longer passwords are 400 before any hashing.
MAX_PASSWORD_CHARS = 1024
NO_STORE = {"Cache-Control": "no-store"}


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    login: Annotated[StrictStr, Field(min_length=1)]
    password: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PASSWORD_CHARS)]


_SELECT_USER = """
SELECT id, login, display_name, role, password_hash, is_active,
       failed_attempts, locked_until
FROM app_user
WHERE lower(login) = lower(%(login)s)
FOR UPDATE
"""

_RECORD_FAILURE = """
UPDATE app_user
SET failed_attempts = %(attempts)s, locked_until = %(locked_until)s
WHERE id = %(id)s
"""

_RESET_FAILURES = """
UPDATE app_user SET failed_attempts = 0, locked_until = NULL WHERE id = %(id)s
"""

# Fixation: a presented cookie that maps to a row is revoked first.
_REVOKE_PRESENTED = """
UPDATE session
SET revoked_at = greatest(%(now)s, created_at)
WHERE token_hash = %(token_hash)s AND revoked_at IS NULL
"""

_INSERT_SESSION = """
INSERT INTO session (
    user_id, token_hash, csrf_hash,
    created_at, last_seen_at, expires_at, idle_expires_at
)
VALUES (
    %(user_id)s, %(token_hash)s, %(csrf_hash)s,
    %(now)s, %(now)s, %(expires_at)s, %(idle_expires_at)s
)
"""

_LOCK_PRESENTED = """
SELECT id FROM session WHERE token_hash = %(token_hash)s FOR UPDATE
"""

_ROTATE_CSRF = """
UPDATE session SET csrf_hash = %(csrf_hash)s WHERE id = %(id)s
"""


async def login(request: Request) -> Response:
    body = await read_strict_body(request, LoginRequest)
    state = request.app.state
    passwords = state.passwords
    presented = presented_token(request)
    issued: tuple[str, str, datetime, datetime] | None = None
    user: dict[str, str] = {}
    locked = False
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            # FOR UPDATE serializes concurrent attempts on one user row.
            cursor = await conn.execute(_SELECT_USER, {"login": body.login})
            row = await cursor.fetchone()
            if row is None or not row[5]:
                # Unknown or inactive: same 401, comparable Argon2 work.
                await run_argon2(
                    state.argon2_limiter, passwords.verify_dummy, body.password
                )
            else:
                user_id, login_, display_name, role, encoded = row[:5]
                failed_attempts, locked_until = row[6], row[7]
                if presented is not None:
                    await conn.execute(
                        _LOCK_PRESENTED, {"token_hash": secret_hash(presented)}
                    )
                # Lock-then-clock (F-S2b1-1): read after the rows are locked.
                now: datetime = state.clock()
                if locked_until is not None and now < locked_until:
                    locked = True
                elif await run_argon2(
                    state.argon2_limiter, passwords.verify, encoded, body.password
                ):
                    issued = await _issue_session(conn, user_id, presented, now)
                    user = {
                        "user_id": str(user_id),
                        "login": login_,
                        "display_name": display_name,
                        "role": role,
                    }
                else:
                    # An expired lock starts a fresh window of five attempts.
                    base = 0 if locked_until is not None else failed_attempts
                    attempts = base + 1
                    await conn.execute(
                        _RECORD_FAILURE,
                        {
                            "id": user_id,
                            "attempts": attempts,
                            "locked_until": now + LOCKOUT
                            if attempts >= MAX_FAILED_ATTEMPTS
                            else None,
                        },
                    )
    if locked:
        raise api_error(423)
    if issued is None:
        raise api_error(401)
    token, csrf_token, expires_at, idle_expires_at = issued
    response = UTF8JSONResponse(
        {
            "user": user,
            "csrf_token": csrf_token,
            "session_expires_at": rfc3339(expires_at),
            "idle_expires_at": rfc3339(idle_expires_at),
        },
        headers=NO_STORE,
    )
    response.headers.append("set-cookie", session_cookie_line(token))
    return response


async def _issue_session(
    conn, user_id: int, presented: str | None, now: datetime
) -> tuple[str, str, datetime, datetime]:
    await conn.execute(_RESET_FAILURES, {"id": user_id})
    if presented is not None:
        await conn.execute(
            _REVOKE_PRESENTED, {"now": now, "token_hash": secret_hash(presented)}
        )
    token = new_secret()
    csrf_token = new_secret()
    expires_at = now + ABSOLUTE_TTL
    idle_expires_at = idle_deadline(now, expires_at)
    await conn.execute(
        _INSERT_SESSION,
        {
            "user_id": user_id,
            "token_hash": secret_hash(token),
            "csrf_hash": secret_hash(csrf_token),
            "now": now,
            "expires_at": expires_at,
            "idle_expires_at": idle_expires_at,
        },
    )
    return token, csrf_token, expires_at, idle_expires_at


async def me(
    request: Request, principal: Annotated[Principal, Depends(require_session)]
) -> Response:
    return UTF8JSONResponse(principal.user_self())


async def csrf(
    request: Request, principal: Annotated[Principal, Depends(require_session)]
) -> Response:
    """Rotate only this session's CSRF secret; cookie and expiry unchanged."""
    token = new_secret()
    state = request.app.state
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            await lock_active_session(conn, state.clock, principal.session_id)
            await conn.execute(
                _ROTATE_CSRF,
                {"id": principal.session_id, "csrf_hash": secret_hash(token)},
            )
    return UTF8JSONResponse({"csrf_token": token}, headers=NO_STORE)


router = stub_router(
    "auth",
    [
        Op("POST", "/api/v1/auth/login", 200, (400, 401, 423, 503)),
        Op("POST", "/api/v1/auth/logout", 204, (401, 403, 503)),
        Op("POST", "/api/v1/auth/logout-all", 204, (401, 403, 503)),
        Op("GET", "/api/v1/auth/me", 200, (401, 503)),
        Op("GET", "/api/v1/auth/csrf", 200, (401, 503)),
        Op("PUT", "/api/v1/auth/password", 200, (400, 401, 403, 503)),
        Op("POST", "/api/v1/auth/password/reset", 204, (400, 503)),
    ],
    handlers={
        ("POST", "/api/v1/auth/login"): login,
        ("GET", "/api/v1/auth/me"): me,
        ("GET", "/api/v1/auth/csrf"): csrf,
    },
)

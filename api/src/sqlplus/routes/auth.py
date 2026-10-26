"""Auth endpoints (docs/API.md «Auth»; docs/SECURITY.md §5.1–§5.3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from sqlplus import reset_tokens
from sqlplus.app import ApiError, UTF8JSONResponse, api_error, csrf_rejected
from sqlplus.clock import rfc3339
from sqlplus.db import assist_connection
from sqlplus.keys import decode_master_key
from sqlplus.passwords import MAX_PASSWORD_CHARS, run_argon2, violates_password_policy
from sqlplus.routes.base import Op, stub_router
from sqlplus.schemas import AuthSession, CsrfToken, UserSelf
from sqlplus.sessions import (
    ABSOLUTE_TTL,
    Principal,
    cleared_cookie_line,
    idle_deadline,
    lock_active_session,
    lock_user_row,
    new_secret,
    presented_token,
    require_session,
    require_session_stages,
    revoke_user_sessions,
    secret_hash,
    session_cookie_line,
)
from sqlplus.strict_json import read_strict_body

MAX_FAILED_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=15)
NO_STORE = {"Cache-Control": "no-store"}
# Decision D5/D6: 400 invalid_request with a message key of their own.
PASSWORD_POLICY = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "auth.password_policy",
)
CURRENT_PASSWORD_INVALID = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "auth.current_password_invalid",
)
# One answer for malformed, expired, forged, replayed and inactive-user
# tokens: no distinguishing detail (docs/API.md Auth).
RESET_TOKEN_INVALID = (
    400,
    "invalid_request",
    "Некорректный запрос",
    "auth.reset_token_invalid",
)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    login: Annotated[StrictStr, Field(min_length=1)]
    password: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PASSWORD_CHARS)]


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # An empty or over-long current_password is a wrong current password
    # (D6), not a malformed DTO: a value beyond D5's maximum can never be
    # the stored password, so the handler classifies both itself.
    current_password: StrictStr
    # The new password follows the shared policy (D5), checked after the
    # strict body with its own message key.
    new_password: StrictStr


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # Plain StrictStr without Field bounds (F-S2b2-2/F-S2b2-8): an empty or
    # over-long new_password is a policy violation, and an empty, over-long
    # or malformed token gets the same reset-invalid key as every other
    # token failure — both classified by the handler.
    token: StrictStr
    new_password: StrictStr


_SELECT_USER = """
SELECT id, password_hash, is_active, failed_attempts, locked_until
FROM app_user
WHERE lower(login) = lower(%(login)s)
FOR UPDATE
"""

_SELECT_LOGIN_USER = """
SELECT login, display_name, role, password_hash, is_active
FROM app_user
WHERE id = %(id)s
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

Issued = tuple[str, str, datetime, datetime]

_SELECT_USER_BY_ID = """
SELECT password_hash, is_active FROM app_user WHERE id = %(id)s FOR UPDATE
"""

_SET_PASSWORD = """
UPDATE app_user
SET password_hash = %(hash)s, password_changed_at = %(now)s
WHERE id = %(id)s
"""

_REVOKE_SESSION = """
UPDATE session SET revoked_at = greatest(%(now)s, created_at)
WHERE id = %(id)s AND revoked_at IS NULL
"""


# S12-AUTH-01: one answer and one Argon2 verify for every failure. A locked,
# unknown or inactive login gets the dummy verify and the same 401 as a wrong
# password, so the status no longer tells them apart. The attempt is counted
# before Argon2 in a short transaction under the user row lock; Argon2 then
# runs with no row lock and no assist connection held, so parallel attempts
# on a known login do not queue behind each other where those on an unknown
# one would not. (A comment, not a docstring: FastAPI would publish it.)
async def login(request: Request) -> Response:
    body = await read_strict_body(request, LoginRequest)
    state = request.app.state
    passwords = state.passwords
    counted = await _count_attempt(state, body.login)
    if counted is None:
        await run_argon2(state.argon2_limiter, passwords.verify_dummy, body.password)
        raise api_error(401)
    user_id, encoded = counted
    if not await run_argon2(
        state.argon2_limiter, passwords.verify, encoded, body.password
    ):
        raise api_error(401)
    presented = presented_token(request)
    issued: Issued | None = None
    user: dict[str, str] = {}
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            cursor = await conn.execute(_SELECT_LOGIN_USER, {"id": user_id})
            row = await cursor.fetchone()
            # Argon2 ran without the row lock: a password change or a
            # deactivation in between leaves the verified hash stale.
            if row is not None and row[3] == encoded and row[4]:
                if presented is not None:
                    await conn.execute(
                        _LOCK_PRESENTED, {"token_hash": secret_hash(presented)}
                    )
                # Lock-then-clock (F-S2b1-1): read after the rows are locked.
                now: datetime = state.clock()
                issued = await _issue_session(conn, user_id, presented, now)
                user = {
                    "user_id": str(user_id),
                    "login": row[0],
                    "display_name": row[1],
                    "role": row[2],
                }
    if issued is None:
        raise api_error(401)
    return _auth_session_response(user, issued)


async def _count_attempt(state, login: str) -> tuple[int, str] | None:
    """Count an attempt of an active, unlocked user before its Argon2 verify.

    Returns the user id and the stored hash to verify, or None for an
    unknown, inactive or locked login, which changes nothing. A correct
    password resets the count when its session is issued.
    """
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            # FOR UPDATE serializes concurrent attempts on one user row.
            cursor = await conn.execute(_SELECT_USER, {"login": login})
            row = await cursor.fetchone()
            if row is None or not row[2]:
                return None
            user_id, encoded, _, failed_attempts, locked_until = row
            # Lock-then-clock (F-S2b1-1): read after the row is locked.
            now: datetime = state.clock()
            if locked_until is not None and now < locked_until:
                return None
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
    return user_id, encoded


def _auth_session_response(user: dict[str, str], issued: Issued) -> UTF8JSONResponse:
    """200 AuthSession: body, no-store and the exact session cookie line."""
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


# Review 2026-10-24, finding 9: a cross-site navigation carries the Lax
# cookie, and the rotation it caused voided the token of the open tab. A
# browser names the initiator; `none` is an address the user typed. A request
# without the header is no browser page and rotates as before.
_ROTATING_FETCH_SITES = frozenset({"same-origin", "none"})


async def csrf(
    request: Request, principal: Annotated[Principal, Depends(require_session)]
) -> Response:
    """Rotate only this session's CSRF secret; cookie and expiry unchanged."""
    sites = request.headers.getlist("sec-fetch-site")
    if sites and (len(sites) != 1 or sites[0] not in _ROTATING_FETCH_SITES):
        raise csrf_rejected()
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


def _cleared_204() -> Response:
    """204 with no body and the cookie cleared by the same attributes."""
    response = Response(status_code=204, headers=NO_STORE)
    response.headers.append("set-cookie", cleared_cookie_line())
    return response


async def logout(
    request: Request, principal: Annotated[Principal, Depends(require_session)]
) -> Response:
    """Revoke only the current session (docs/API.md Auth)."""
    state = request.app.state
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            # The CSRF hash too: a rotation after the guard decides here.
            now = await lock_active_session(
                conn, state.clock, principal.session_id, principal.csrf_hash
            )
            await conn.execute(
                _REVOKE_SESSION, {"id": principal.session_id, "now": now}
            )
    return _cleared_204()


async def logout_all(
    request: Request, principal: Annotated[Principal, Depends(require_session)]
) -> Response:
    """Revoke every session of the user, the current one included."""
    state = request.app.state
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            # Same lock order as login (user row, then session rows), so a
            # concurrent login cannot outlive this revocation.
            await lock_user_row(conn, principal.user_id)
            now = await lock_active_session(
                conn, state.clock, principal.session_id, principal.csrf_hash
            )
            await revoke_user_sessions(conn, principal.user_id, now)
    return _cleared_204()


async def change_password(
    request: Request, principal: Annotated[Principal, Depends(require_session_stages)]
) -> Response:
    """PUT /api/v1/auth/password: verify, revoke all, reissue one session."""
    body = await read_strict_body(request, PasswordChangeRequest)
    if violates_password_policy(body.new_password):
        raise ApiError(*PASSWORD_POLICY)
    state = request.app.state
    issued: Issued | None = None
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            # FOR UPDATE on the user row serializes this against logins.
            cursor = await conn.execute(_SELECT_USER_BY_ID, {"id": principal.user_id})
            row = await cursor.fetchone()
            if row is None or not row[1]:
                raise api_error(401)
            # The guard ran before this transaction: re-lock the presented
            # session inside it (F-S2b2-7), so a logout/logout-all that
            # commits in between fails this request instead of being
            # overtaken by a reissued session. The row stays locked until
            # commit and its clock reading covers every write below. The CSRF
            # hash is checked again under that lock (S12-AUTH-02).
            now: datetime = await lock_active_session(
                conn, state.clock, principal.session_id, principal.csrf_hash
            )
            if len(body.current_password) > MAX_PASSWORD_CHARS:
                # Beyond D5's maximum the value can never be the stored
                # password: a failed verify (D6) without Argon2 work.
                raise ApiError(*CURRENT_PASSWORD_INVALID)
            if not await run_argon2(
                state.argon2_limiter,
                state.passwords.verify,
                row[0],
                body.current_password,
            ):
                # Decision D6: 400, not 401 — the browser keeps its session.
                raise ApiError(*CURRENT_PASSWORD_INVALID)
            encoded = await run_argon2(
                state.argon2_limiter, state.passwords.hash, body.new_password
            )
            await conn.execute(
                _SET_PASSWORD,
                {"id": principal.user_id, "hash": encoded, "now": now},
            )
            await revoke_user_sessions(conn, principal.user_id, now)
            issued = await _issue_session(conn, principal.user_id, None, now)
    assert issued is not None
    return _auth_session_response(principal.user_self(), issued)


_RESET_LOCK_USER = """
SELECT is_active, password_changed_at, password_hash, reset_epoch FROM app_user
WHERE id = %(id)s FOR UPDATE
"""

_RESET_APPLY = """
UPDATE app_user
SET password_hash = %(hash)s, password_changed_at = %(now)s,
    failed_attempts = 0, locked_until = NULL
WHERE id = %(id)s
"""


async def reset_password(request: Request) -> Response:
    """POST /api/v1/auth/password/reset: public token, no session, no CSRF.

    One transaction with the user row locked: the token is checked first
    (shape, MAC in constant time, expiry against the clock read after the
    lock, active user, current `password_changed_at` and password hash) and
    only an accepted token reaches the password policy. Success writes a
    fresh-salted hash and a new `password_changed_at`, which consumes the
    presented link and every earlier one (decision D13), revokes every
    session of the user and creates no session.
    """
    body = await read_strict_body(request, PasswordResetRequest)
    token = reset_tokens.parse(body.token)
    if token is None:
        raise ApiError(*RESET_TOKEN_INVALID)
    state = request.app.state
    master = decode_master_key(state.settings.secret_key.get_secret_value())
    if master is None:
        # Unreachable through load_settings (decision D7).
        raise api_error(500)
    async with assist_connection(state.assist_pool) as conn:
        async with conn.transaction():
            cursor = await conn.execute(_RESET_LOCK_USER, {"id": token.user_id})
            row = await cursor.fetchone()
            # Lock-then-clock: expiry is compared with this reading, in the
            # same transaction that holds the row lock. reset_epoch retires
            # the links issued before a deactivation or a revoke-all.
            now: datetime = state.clock()
            if (
                row is None
                or not row[0]
                or not reset_tokens.verify(
                    master, token, now, row[1], row[2], reset_epoch=row[3]
                )
            ):
                raise ApiError(*RESET_TOKEN_INVALID)
            # A policy violation changes nothing and leaves the link usable.
            if violates_password_policy(body.new_password):
                raise ApiError(*PASSWORD_POLICY)
            encoded = await run_argon2(
                state.argon2_limiter, state.passwords.hash, body.new_password
            )
            await conn.execute(
                _RESET_APPLY,
                {"id": token.user_id, "hash": encoded, "now": now},
            )
            await revoke_user_sessions(conn, token.user_id, now)
    return Response(status_code=204, headers=NO_STORE)


router = stub_router(
    "auth",
    [
        Op(
            "POST",
            "/api/v1/auth/login",
            200,
            (400, 401, 503),
            request_model=LoginRequest,
            success_model=AuthSession,
        ),
        Op("POST", "/api/v1/auth/logout", 204, (401, 403, 503)),
        Op("POST", "/api/v1/auth/logout-all", 204, (401, 403, 503)),
        Op("GET", "/api/v1/auth/me", 200, (401, 503), success_model=UserSelf),
        Op("GET", "/api/v1/auth/csrf", 200, (401, 403, 503), success_model=CsrfToken),
        Op(
            "PUT",
            "/api/v1/auth/password",
            200,
            (400, 401, 403, 503),
            request_model=PasswordChangeRequest,
            success_model=AuthSession,
        ),
        Op(
            "POST",
            "/api/v1/auth/password/reset",
            204,
            (400, 503),
            request_model=PasswordResetRequest,
        ),
    ],
    handlers={
        ("POST", "/api/v1/auth/login"): login,
        ("POST", "/api/v1/auth/logout"): logout,
        ("POST", "/api/v1/auth/logout-all"): logout_all,
        ("GET", "/api/v1/auth/me"): me,
        ("GET", "/api/v1/auth/csrf"): csrf,
        ("PUT", "/api/v1/auth/password"): change_password,
        ("POST", "/api/v1/auth/password/reset"): reset_password,
    },
)

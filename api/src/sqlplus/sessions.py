"""Session secrets, the session cookie and the ordered session guard.

docs/SECURITY.md §5.2–§5.3. Secrets are 32 CSPRNG bytes in unpadded
base64url (decision D2); the database keeps only SHA-256 of the wire
string. Guard stages run in the API.md order: session → CSRF → role gate.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request

from sqlplus.app import access_denied, api_error, csrf_rejected
from sqlplus.db import assist_connection

# S12-WEB-01: under __Host- the browser refuses this name from a sibling
# subdomain (Secure, Path=/ and no Domain are required).
COOKIE_NAME = "__Host-sqlplus_session"
# RFC 6265: only SP and HTAB surround a cookie name or value.
_COOKIE_WSP = " \t"
CSRF_HEADER = "x-csrf-token"
IDLE_TTL = timedelta(minutes=30)
ABSOLUTE_TTL = timedelta(hours=12)
SECRET_BYTES = 32
# 32 bytes → 43 base64url characters without padding.
_WIRE_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{43}")
# The CSRF stage covers every authenticated mutating method; login and the
# public password reset are unauthenticated exceptions.
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def new_secret() -> str:
    raw = secrets.token_bytes(SECRET_BYTES)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def secret_hash(wire: str) -> bytes:
    return hashlib.sha256(wire.encode("ascii")).digest()


def session_cookie_line(token: str) -> str:
    """Exact Set-Cookie value (decision D4): no Domain, Max-Age or Expires."""
    return f"{COOKIE_NAME}={token}; HttpOnly; Secure; SameSite=Lax; Path=/"


def cleared_cookie_line() -> str:
    """Logout Set-Cookie: the same attributes, Max-Age=0, no Domain.

    SECURITY §5.3: logout clears the cookie with the same Path/SameSite/
    Secure attributes (an Expires in the past next to Max-Age=0 is fine).
    """
    return f'{COOKIE_NAME}=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/'


def presented_token(request: Request) -> str | None:
    """The session cookie if it is the only one and has the wire shape.

    S12-WEB-01: the name compares exactly, over every Cookie field.
    Starlette's parser strips Unicode whitespace from a name and keeps the
    last duplicate, so a name led by U+00A0, which a sibling subdomain may
    set past the browser's prefix check, would read as this one. Two values
    for the name are no session: the genuine one cannot be told apart.
    """
    values = [
        value.strip(_COOKIE_WSP)
        for field in request.headers.getlist("cookie")
        for name, eq, value in (pair.partition("=") for pair in field.split(";"))
        if eq and name.strip(_COOKIE_WSP) == COOKIE_NAME
    ]
    if len(values) != 1 or not _WIRE_SECRET_RE.fullmatch(values[0]):
        return None
    return values[0]


def idle_deadline(now: datetime, expires_at: datetime) -> datetime:
    return min(expires_at, now + IDLE_TTL)


@dataclass(frozen=True)
class Principal:
    session_id: int
    user_id: int
    login: str
    display_name: str
    role: str
    # SHA-256 of this session's CSRF secret, for the guard's CSRF stage.
    csrf_hash: bytes

    def user_self(self) -> dict[str, str]:
        return {
            "user_id": str(self.user_id),
            "login": self.login,
            "display_name": self.display_name,
            "role": self.role,
        }


def is_active(
    now: datetime,
    revoked_at: datetime | None,
    user_active: bool,
    idle_expires_at: datetime,
    expires_at: datetime,
) -> bool:
    """SECURITY §5.2: not revoked, active user, now before both deadlines."""
    return (
        revoked_at is None
        and user_active
        and now < idle_expires_at
        and now < expires_at
    )


# Lock-then-clock (F-S2b1-1): no time predicate in SQL. The clock is read
# after the row lock, so a request held between reading and deciding cannot
# act on a deadline another request has already seen pass.
_SELECT_SESSION = """
SELECT s.id, u.id, u.login, u.display_name, u.role, s.csrf_hash,
       s.revoked_at, u.is_active, s.idle_expires_at, s.expires_at
FROM session AS s
JOIN app_user AS u ON u.id = s.user_id
WHERE s.token_hash = %(token_hash)s
FOR SHARE OF s
"""

_LOCK_SESSION = """
SELECT s.revoked_at, u.is_active, s.idle_expires_at, s.expires_at, s.csrf_hash
FROM session AS s
JOIN app_user AS u ON u.id = s.user_id
WHERE s.id = %(id)s
FOR UPDATE OF s
"""

# expires_at never moves; greatest() keeps session_time_order_ck if the
# wall clock stepped back.
_REFRESH_IDLE = """
UPDATE session
SET last_seen_at = greatest(%(now)s, created_at),
    idle_expires_at = least(expires_at, %(idle)s)
WHERE id = %(id)s
"""


async def lock_active_session(
    conn, clock, session_id: int, csrf_hash: bytes | None = None
) -> datetime:
    """Lock the session row, then read the clock; 401 unless still active.

    With `csrf_hash` (the one the CSRF stage accepted) the row must still
    carry it, else 403 csrf: a rotation that committed after the CSRF stage
    read the row would otherwise let the old token through (S12-AUTH-02).
    """
    cursor = await conn.execute(_LOCK_SESSION, {"id": session_id})
    row = await cursor.fetchone()
    now: datetime = clock()
    if row is None or not is_active(now, *row[:4]):
        raise api_error(401)
    if csrf_hash is not None and not hmac.compare_digest(bytes(row[4]), csrf_hash):
        raise csrf_rejected()
    return now


async def _session_stage(request: Request) -> Principal:
    token = presented_token(request)
    if token is None:
        raise api_error(401)
    async with assist_connection(request.app.state.assist_pool) as conn:
        async with conn.transaction():
            cursor = await conn.execute(
                _SELECT_SESSION, {"token_hash": secret_hash(token)}
            )
            row = await cursor.fetchone()
            now: datetime = request.app.state.clock()
            # Decide while FOR SHARE is still held (F-S2b1-5).
            if row is None or not is_active(now, *row[6:]):
                raise api_error(401)
    session_id, user_id, login, display_name, role, csrf_hash = row[:6]
    return Principal(session_id, user_id, login, display_name, role, csrf_hash)


def _csrf_stage(request: Request, principal: Principal) -> None:
    """The header's SHA-256 against this session's csrf_hash, constant time.

    A missing or foreign token (another session of the same user included)
    is 403 csrf before any role or resource lookup.
    """
    header = request.headers.get(CSRF_HEADER)
    if header is None:
        raise csrf_rejected()
    try:
        digest = secret_hash(header)
    except UnicodeEncodeError:
        # Non-ASCII header bytes cannot encode to a wire secret.
        raise csrf_rejected() from None
    if not hmac.compare_digest(digest, principal.csrf_hash):
        raise csrf_rejected()


def accepted_csrf(request: Request, principal: Principal) -> bytes | None:
    """The CSRF hash a mutating request was accepted with, else None."""
    return principal.csrf_hash if request.method in MUTATING_METHODS else None


async def _refresh_idle(request: Request, principal: Principal) -> None:
    # The guard's last step and the first under the session row lock: the
    # session and CSRF stages decided on the row as read before it, so both
    # decisions are repeated here (S12-AUTH-02).
    async with assist_connection(request.app.state.assist_pool) as conn:
        async with conn.transaction():
            now = await lock_active_session(
                conn,
                request.app.state.clock,
                principal.session_id,
                accepted_csrf(request, principal),
            )
            await conn.execute(
                _REFRESH_IDLE,
                {"id": principal.session_id, "now": now, "idle": now + IDLE_TTL},
            )


# Same lock order everywhere: the app_user row first, then session rows
# (login locks the user row, then the presented session row).
_LOCK_USER = """
SELECT id FROM app_user WHERE id = %(id)s FOR UPDATE
"""

# Every revocation path writes greatest(now, created_at) so a clock behind
# the one that created the row never violates session_time_order_ck.
_REVOKE_USER_SESSIONS = """
UPDATE session SET revoked_at = greatest(%(now)s, created_at)
WHERE user_id = %(user_id)s AND revoked_at IS NULL
"""


async def lock_user_row(conn, user_id: int) -> None:
    await conn.execute(_LOCK_USER, {"id": user_id})


async def revoke_user_sessions(conn, user_id: int, now: datetime) -> None:
    await conn.execute(_REVOKE_USER_SESSIONS, {"user_id": user_id, "now": now})


async def require_session_stages(request: Request) -> Principal:
    """Validate session and CSRF without changing the session row."""
    principal = await _session_stage(request)
    if request.method in MUTATING_METHODS:
        _csrf_stage(request, principal)
    return principal


class SessionGuard:
    """Validate all request stages, then refresh the accepted session."""

    async def __call__(self, request: Request) -> Principal:
        principal = await require_session_stages(request)
        await _refresh_idle(request, principal)
        return principal


require_session = SessionGuard()


GuardStage = Callable[[Request, Principal], Awaitable[None]]


def require_guard(
    *roles: str, stages: Sequence[GuardStage] = ()
) -> Callable[[Request], Awaitable[Principal]]:
    """Build one accepted guard: session, CSRF, role, stages, then refresh."""
    if not roles:
        raise ValueError("require_guard needs at least one role")

    async def _guard(request: Request) -> Principal:
        if getattr(request.state, "guard_accepted", False):
            raise RuntimeError("a request may accept only one composed guard")
        principal = await require_session_stages(request)
        if principal.role not in roles:
            raise access_denied()
        for stage in stages:
            await stage(request, principal)
        await _refresh_idle(request, principal)
        request.state.guard_accepted = True
        return principal

    return _guard


def require_role(*roles: str) -> Callable[[Request], Awaitable[Principal]]:
    """Role-only composed guard that refreshes only on acceptance."""
    return require_guard(*roles)

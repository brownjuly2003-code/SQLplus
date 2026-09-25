"""Reusable connection ACL admission stage (docs/API.md guard stage 4)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence

from fastapi import Request

from sqlplus.app import access_denied
from sqlplus.db import assist_connection
from sqlplus.sessions import GuardStage, Principal, require_guard

ConnectionIdExtractor = Callable[[Request], int | Awaitable[int]]


async def can_use(request: Request, principal: Principal, connection_id: int) -> bool:
    """Return whether this active connection has an effective use grant.

    This is intentionally one assist query and has no dependency on target
    pools, secret resolution, or a target connection.
    """
    async with assist_connection(request.app.state.assist_pool) as conn:
        cursor = await conn.execute(
            "SELECT 1 FROM connection AS c WHERE c.id = %(connection_id)s "
            "AND c.is_active AND EXISTS ("
            "SELECT 1 FROM connection_acl AS acl "
            "WHERE acl.connection_id = c.id AND acl.can_use "
            "AND (acl.user_id = %(user_id)s OR acl.role = %(role)s)"
            ")",
            {
                "connection_id": connection_id,
                "user_id": principal.user_id,
                "role": principal.role,
            },
        )
        return await cursor.fetchone() is not None


def connection_use_stage(extract_connection_id: ConnectionIdExtractor) -> GuardStage:
    """Build the target-free connection ACL stage for a composed guard."""

    async def _connection_acl_stage(request: Request, principal: Principal) -> None:
        connection_id = extract_connection_id(request)
        if inspect.isawaitable(connection_id):
            connection_id = await connection_id
        if not await can_use(request, principal, connection_id):
            raise access_denied()

    return _connection_acl_stage


def require_connection_use(
    extract_connection_id: ConnectionIdExtractor,
    *roles: str,
    resource_stages: Sequence[GuardStage] = (),
):
    """Compose role, resource ACL and ``can_use`` before one idle refresh."""
    return require_guard(
        *roles,
        stages=(*resource_stages, connection_use_stage(extract_connection_id)),
    )

"""User-change service operation (docs/SECURITY.md §7.0).

S2b proves password/role/activity revocation through this service call;
the HTTP `PATCH /api/v1/admin/users/{user_id}` row stays a 501 stub
until S10 wires it to this operation.
"""

from __future__ import annotations

from datetime import datetime

from sqlplus.app import api_error
from sqlplus.db import assist_connection
from sqlplus.sessions import revoke_user_sessions

_SELECT_USER = """
SELECT role, is_active FROM app_user WHERE id = %(id)s FOR UPDATE
"""

_SET_ROLE = """
UPDATE app_user SET role = %(role)s WHERE id = %(id)s
"""

_SET_ACTIVE = """
UPDATE app_user SET is_active = %(active)s WHERE id = %(id)s
"""


async def change_user(
    pool,
    clock,
    user_id: int,
    *,
    role: str | None = None,
    is_active: bool | None = None,
) -> None:
    """Change role/activity and revoke the sessions the change invalidates.

    A role change and a deactivation revoke all of the user's sessions in
    the same transaction; a reactivation revokes nothing and revives
    nothing; an unchanged value is a no-op without revocation.
    """
    async with assist_connection(pool) as conn:
        async with conn.transaction():
            cursor = await conn.execute(_SELECT_USER, {"id": user_id})
            row = await cursor.fetchone()
            if row is None:
                raise api_error(404)
            current_role, current_active = row
            # Lock-then-clock: the timestamp is read after the row lock.
            now: datetime = clock()
            role_changed = role is not None and role != current_role
            deactivating = is_active is not None and not is_active and current_active
            if role_changed:
                await conn.execute(_SET_ROLE, {"id": user_id, "role": role})
            if is_active is not None and is_active != current_active:
                await conn.execute(_SET_ACTIVE, {"id": user_id, "active": is_active})
            if role_changed or deactivating:
                await revoke_user_sessions(conn, user_id, now)

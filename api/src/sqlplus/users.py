"""User-change service operation (docs/SECURITY.md §7.0; S10 admin)."""

from __future__ import annotations

from datetime import datetime

from sqlplus.app import api_error
from sqlplus.db import assist_connection
from sqlplus.sessions import revoke_user_sessions

USER_COLUMNS = (
    "id",
    "login",
    "display_name",
    "role",
    "is_active",
    "failed_attempts",
    "locked_until",
    "password_changed_at",
    "created_at",
)
USER_SELECT = ", ".join(USER_COLUMNS)

_SELECT_USER = """
SELECT role, is_active FROM app_user WHERE id = %(id)s FOR UPDATE
"""

_SET_ROLE = """
UPDATE app_user SET role = %(role)s WHERE id = %(id)s
"""

_SET_ACTIVE = """
UPDATE app_user SET is_active = %(active)s WHERE id = %(id)s
"""

# The reset MAC binds reset_epoch, so the links issued before a deactivation
# stay dead after a reactivation (S12-AUTH-02).
_RETIRE_RESET_LINKS = """
UPDATE app_user SET reset_epoch = reset_epoch + 1 WHERE id = %(id)s
"""


async def change_user(
    pool,
    clock,
    user_id: int,
    *,
    role: str | None = None,
    is_active: bool | None = None,
    display_name: str | None = None,
) -> dict:
    """Change role/activity and revoke the sessions the change invalidates.

    A role change and a deactivation revoke all of the user's sessions in
    the same transaction, and a deactivation also retires the user's reset
    links; a reactivation revokes nothing and revives nothing; an unchanged
    value is a no-op without revocation.
    """
    async with assist_connection(pool) as conn, conn.transaction():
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
        if display_name is not None:
            await conn.execute(
                "UPDATE app_user SET display_name = %(name)s WHERE id = %(id)s",
                {"id": user_id, "name": display_name},
            )
        if role_changed or deactivating:
            await revoke_user_sessions(conn, user_id, now)
        if deactivating:
            await conn.execute(_RETIRE_RESET_LINKS, {"id": user_id})
        cursor = await conn.execute(
            f"SELECT {USER_SELECT} FROM app_user WHERE id = %(id)s",
            {"id": user_id},
        )
        return dict(zip(USER_COLUMNS, await cursor.fetchone(), strict=True))

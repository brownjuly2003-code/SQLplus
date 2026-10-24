"""app_user.reset_epoch: the generation of a user's password reset links.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-24

The reset MAC binds reset_epoch; a deactivation and `sqlplus sessions
revoke-all` raise it, so the links issued before them stay dead after a
reactivation (S12-AUTH-02). docs/DATA_MODEL.md shows the column in the
app_user DDL; this revision is immutable and does not read that file.
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _exec_sql(sql: str) -> None:
    """Run multi-statement DDL on the psycopg connection (simple query)."""
    bind = op.get_bind()
    dbapi = bind.connection.dbapi_connection
    inner = getattr(dbapi, "driver_connection", None)
    if inner is not None and hasattr(inner, "execute"):
        inner.execute(sql)
        return
    if dbapi is None or not hasattr(dbapi, "execute"):
        raise RuntimeError("psycopg connection is not available for DDL")
    dbapi.execute(sql)


UPGRADE_SQL = r"""
ALTER TABLE app_user
    ADD COLUMN reset_epoch integer NOT NULL DEFAULT 0,
    ADD CONSTRAINT app_user_reset_epoch_ck
        CHECK (reset_epoch >= 0);
"""

DOWNGRADE_SQL = r"""
ALTER TABLE app_user
    DROP CONSTRAINT app_user_reset_epoch_ck,
    DROP COLUMN reset_epoch;
"""


def upgrade() -> None:
    _exec_sql(UPGRADE_SQL)


def downgrade() -> None:
    _exec_sql(DOWNGRADE_SQL)

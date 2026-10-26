"""connection: an env secret names only a SQLPLUS_TARGET_PASSWORD_ variable.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-25

A write of secret_provider or secret_payload that stores provider env with
any other variable name is refused (S12-TARGET-06). A trigger, not a CHECK:
PostgreSQL checks a CHECK, even a NOT VALID one, on every new row version,
so a row stored before this revision could not be renamed or deactivated
without a new secret. Such a row stays, and the API does not read its
variable. docs/DATA_MODEL.md shows the function and trigger in the connection
DDL; this revision is immutable and does not read that file.
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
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
CREATE FUNCTION enforce_connection_env_var()
RETURNS trigger
LANGUAGE plpgsql
AS $env_var$
BEGIN
    IF NEW.secret_provider = 'env'
        AND (NEW.secret_payload ->> 'env_var')
            !~ '^SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]{1,104}$' THEN
        RAISE EXCEPTION
            'connection env secret must name a SQLPLUS_TARGET_PASSWORD_ variable'
            USING ERRCODE = '23514',
                CONSTRAINT = 'connection_env_var_trg';
    END IF;
    RETURN NEW;
END;
$env_var$;

CREATE TRIGGER connection_env_var_trg
BEFORE INSERT OR UPDATE OF secret_provider, secret_payload ON connection
FOR EACH ROW EXECUTE FUNCTION enforce_connection_env_var();
"""

DOWNGRADE_SQL = r"""
DROP TRIGGER connection_env_var_trg ON connection;
DROP FUNCTION enforce_connection_env_var();
"""


def upgrade() -> None:
    _exec_sql(UPGRADE_SQL)


def downgrade() -> None:
    _exec_sql(DOWNGRADE_SQL)

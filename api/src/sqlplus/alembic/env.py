"""Alembic environment: URL from SQLPLUS_DATABASE_URL, never logged."""

from __future__ import annotations

import os
from logging.config import fileConfig

from psycopg.conninfo import conninfo_to_dict
from sqlalchemy import create_engine
from sqlalchemy.engine.url import URL, make_url
from sqlalchemy.pool import NullPool

from alembic import context
from sqlplus.config import DATABASE_URL_FORM, DATABASE_URL_VAR, valid_conninfo

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _database_url() -> str:
    url = os.environ.get(DATABASE_URL_VAR)
    if url is None or url == "":
        raise RuntimeError(f"{DATABASE_URL_VAR} is missing or empty")
    return url


def _sqlalchemy_url(url: str) -> URL:
    if url.startswith("postgresql+psycopg://"):
        return make_url(url)
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return make_url("postgresql+psycopg://" + url[len(prefix) :])
    if not valid_conninfo(url):
        # S12-DISC-01: the parse error of libpq would quote the bad token.
        raise RuntimeError(f"{DATABASE_URL_VAR} {DATABASE_URL_FORM}")
    params = conninfo_to_dict(url)
    if not params.get("dbname"):
        raise RuntimeError(f"{DATABASE_URL_VAR} must be a PostgreSQL URL")
    port_raw = params.get("port")
    port = int(port_raw) if port_raw else None
    return URL.create(
        drivername="postgresql+psycopg",
        username=params.get("user"),
        password=params.get("password"),
        host=params.get("host"),
        port=port,
        database=params.get("dbname"),
    )


def run_migrations_offline() -> None:
    raise RuntimeError("offline migrations are not supported")


def run_migrations_online() -> None:
    connectable = create_engine(
        _sqlalchemy_url(_database_url()),
        echo=False,
        hide_parameters=True,
        poolclass=NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

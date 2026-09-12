import os

import alembic
import argon2
import fastapi
import httpx2
import pglast
import psycopg
import psycopg_pool
import pydantic
import uvicorn
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from app import app


def test_required_packages_import() -> None:
    assert all(
        module is not None
        for module in (
            alembic,
            argon2,
            fastapi,
            httpx2,
            pglast,
            psycopg,
            psycopg_pool,
            pydantic,
            uvicorn,
        )
    )


def test_pglast_parses_parameterized_select() -> None:
    statements = pglast.parse_sql(
        "SELECT $1::integer AS low, $2::integer AS high, $3::integer AS nullable_value"
    )
    assert len(statements) == 1


def test_psycopg_reads_northwind_as_read_only_role() -> None:
    port = os.environ.get("SQLPLUS_PGPORT", "5432")
    with psycopg.connect(
        f"host=localhost port={port} dbname=northwind user=northwind_ro"
    ) as connection:
        row = connection.execute("SELECT count(*) FROM orders").fetchone()
    assert row == (830,)


def test_argon2_hash_verify_roundtrip() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost=10_240, parallelism=1)
    encoded = hasher.hash("sqlplus-toolchain-spike")
    assert hasher.verify(encoded, "sqlplus-toolchain-spike")


def test_health_endpoint() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

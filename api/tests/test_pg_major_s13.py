"""S13 matrix: SQLPLUS_TEST_PG_MAJOR selects the PostgreSQL major of a run.

Dev runs on 16 by default; env/pg_matrix.py clusters on 17 and 18 are chosen
together with SQLPLUS_TEST_ADMIN_URL. A server of another major fails the run
instead of passing it silently.
"""

from __future__ import annotations

import os

import psycopg
import pytest
from pgutil import ADMIN_URL_VAR, PG_MAJOR_VAR, require_postgres


def test_unknown_major_fails_before_any_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(PG_MAJOR_VAR, "15")
    # Nothing listens on port 1: a connection attempt would fail differently.
    monkeypatch.setenv(ADMIN_URL_VAR, "postgresql://postgres@localhost:1/postgres")
    with pytest.raises(pytest.fail.Exception, match="must be 16, 17 or 18, got '15'"):
        require_postgres()


def test_server_of_another_major_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    admin_url = require_postgres()
    with psycopg.connect(admin_url, connect_timeout=3) as conn:
        row = conn.execute("SHOW server_version_num").fetchone()
    assert row is not None
    live = int(row[0]) // 10000
    assert str(live) == os.environ.get(PG_MAJOR_VAR, "16")

    monkeypatch.setenv(PG_MAJOR_VAR, "17" if live == 18 else "18")
    with pytest.raises(pytest.fail.Exception, match=r"require version 1[78] "):
        require_postgres()

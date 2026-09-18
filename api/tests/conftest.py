"""Shared environment for api tests (no PostgreSQL)."""

from __future__ import annotations

import pytest

SENTINEL_DSN_PASSWORD = "s2a1-sentinel-dsn"
SENTINEL_SECRET_KEY = "s2a1-sentinel-key"
DATABASE_URL = (
    f"postgresql://sqlplus:{SENTINEL_DSN_PASSWORD}@assist.example.test:5432/assist"
)


@pytest.fixture(autouse=True)
def sqlplus_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", SENTINEL_SECRET_KEY)

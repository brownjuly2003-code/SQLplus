"""Shared environment for api tests (no PostgreSQL)."""

from __future__ import annotations

import base64

import pytest

SENTINEL_DSN_PASSWORD = "s2a1-sentinel-dsn"
# A valid master key (decision D7: 32 bytes, canonical unpadded base64url,
# 43 characters) that still starts with the S2a1 sentinel prefix, so every
# existing assertion on "s2a1-sentinel-key" keeps catching a leak.
SENTINEL_SECRET_KEY = "s2a1-sentinel-keyC9zS55i4KZ26sAtHJWAOYmhvVI"
assert len(SENTINEL_SECRET_KEY) == 43
assert (
    base64.urlsafe_b64encode(
        base64.urlsafe_b64decode(SENTINEL_SECRET_KEY + "=")
    ).rstrip(b"=")
    == SENTINEL_SECRET_KEY.encode()
)
DATABASE_URL = (
    f"postgresql://sqlplus:{SENTINEL_DSN_PASSWORD}@assist.example.test:5432/assist"
)


@pytest.fixture(autouse=True)
def sqlplus_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", SENTINEL_SECRET_KEY)

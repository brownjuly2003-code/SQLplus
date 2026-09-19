"""GET /health/ready: envelope, closed check states, live still probes nothing."""

from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
import time
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from pgutil import require_postgres, throwaway_database, upgrade_head
from sqlplus.app import TRACE_HEADER, create_app

ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}
JSON_TYPE = "application/json; charset=utf-8"
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
UNREACH_USER = "sqlplus_unreach_user"
UNREACH_PASSWORD = "s2a2-unreach-pw"
UNREACH_DB = "sqlplus_unreach_db"


@pytest.fixture(autouse=True)
def windows_selector() -> Iterator[None]:
    if sys.platform != "win32":
        yield
        return
    previous = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(previous)


@pytest.fixture
def throwaway_url() -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        yield url


def test_health_live_ok_control_without_database() -> None:
    """FALSE-REJECT CONTROL: /health/live still accepted after /health/ready."""
    with TestClient(create_app()) as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"] == JSON_TYPE
    assert "set-cookie" not in response.headers
    assert re.fullmatch(UUID_RE, response.headers[TRACE_HEADER])


def test_ready_503_unreachable_closed_port(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    occupier = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        occupier.bind(("127.0.0.1", 0))
        port = occupier.getsockname()[1]
    finally:
        occupier.close()
    url = (
        f"postgresql://{UNREACH_USER}:{UNREACH_PASSWORD}@127.0.0.1:{port}/{UNREACH_DB}"
    )
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    with TestClient(create_app()) as client:
        capsys.readouterr()
        started = time.perf_counter()
        live = client.get("/health/live")
        ready = client.get("/health/ready")
        elapsed = time.perf_counter() - started
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert elapsed < 3.0
    assert ready.status_code == 503
    assert ready.headers["content-type"] == JSON_TYPE
    assert "set-cookie" not in ready.headers
    body = ready.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "service_unavailable"
    assert body["details"]["message_key"] == "health.not_ready"
    assert body["details"]["checks"] == {
        "assist": "unavailable",
        "migrations": "unknown",
    }
    assert body["trace_id"] == ready.headers[TRACE_HEADER]
    dumped = json.dumps(body)
    for needle in (UNREACH_PASSWORD, UNREACH_USER, UNREACH_DB, str(port), url):
        assert needle not in dumped
        assert needle not in output
    for needle in (
        "Connection refused",
        "OperationalError",
        "sqlstate",
        "password",
        UNREACH_PASSWORD,
        f":{port}",
        UNREACH_USER,
    ):
        assert needle not in output


def test_ready_200_on_migrated_database(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    upgrade_head()
    with TestClient(create_app()) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.headers["content-type"] == JSON_TYPE
    assert "set-cookie" not in ready.headers
    assert ready.json() == {
        "status": "ready",
        "checks": {"assist": "ok", "migrations": "ok"},
    }
    assert re.fullmatch(UUID_RE, ready.headers[TRACE_HEADER])


def test_ready_503_missing_without_alembic_version(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    with TestClient(create_app()) as client:
        ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.headers["content-type"] == JSON_TYPE
    body = ready.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "service_unavailable"
    assert body["details"]["message_key"] == "health.not_ready"
    assert body["details"]["checks"] == {"assist": "ok", "migrations": "missing"}
    assert body["trace_id"] == ready.headers[TRACE_HEADER]


def test_ready_503_mismatch_foreign_revision(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    with psycopg.connect(throwaway_url) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('deadbeef')")
        conn.commit()
    with TestClient(create_app()) as client:
        ready = client.get("/health/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["error_class"] == "service_unavailable"
    assert body["details"]["checks"] == {"assist": "ok", "migrations": "mismatch"}
    assert body["trace_id"] == ready.headers[TRACE_HEADER]


def test_ready_503_unavailable_when_revision_check_hangs(
    throwaway_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", throwaway_url)
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    upgrade_head()
    holder = psycopg.connect(throwaway_url)
    try:
        holder.execute("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE")
        with TestClient(create_app()) as client:
            started = time.perf_counter()
            ready = client.get("/health/ready")
            elapsed = time.perf_counter() - started
            live = client.get("/health/live")
    finally:
        holder.rollback()
        holder.close()
    assert elapsed < 3.0
    assert ready.status_code == 503
    assert ready.headers["content-type"] == JSON_TYPE
    body = ready.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "service_unavailable"
    assert body["details"]["message_key"] == "health.not_ready"
    assert body["details"]["checks"] == {
        "assist": "unavailable",
        "migrations": "unknown",
    }
    assert body["trace_id"] == ready.headers[TRACE_HEADER]
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

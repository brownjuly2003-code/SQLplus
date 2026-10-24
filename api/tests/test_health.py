"""Health/live, 404 envelope, and allowlisted access log."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from sqlplus.app import TRACE_HEADER, create_app
from sqlplus.log import ALLOWED_FIELDS

SENTINEL_QUERY = "s2a1-sentinel-query"
SENTINEL_COOKIE = "s2a1-sentinel-cookie"
SENTINEL_HEADER = "s2a1-sentinel-header"
SENTINEL_UA = "s2a1-sentinel-ua"
SENTINEL_DSN_PASSWORD = "s2a1-sentinel-dsn"
SENTINEL_SECRET_KEY = "s2a1-sentinel-key"
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}
SENTINELS = (
    SENTINEL_DSN_PASSWORD,
    SENTINEL_SECRET_KEY,
    SENTINEL_QUERY,
    SENTINEL_COOKIE,
    SENTINEL_HEADER,
    SENTINEL_UA,
)


def _client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=True)


def _json_records(stdout: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        payload = json.loads(stripped)
        assert isinstance(payload, dict)
        records.append(payload)
    return records


def test_health_live_ok_control() -> None:
    with _client() as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert "set-cookie" not in response.headers
    assert re.fullmatch(UUID_RE, response.headers[TRACE_HEADER])


def test_unknown_path_404_envelope_matches_trace_id() -> None:
    with _client() as client:
        response = client.get("/no-such-path")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    body = response.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "not_found"
    assert isinstance(body["message"], str)
    assert isinstance(body["details"], dict)
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert re.fullmatch(UUID_RE, body["trace_id"])


def test_access_record_allowlist_and_sentinels(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with _client() as client:
        capsys.readouterr()
        client.cookies.set("__Host-sqlplus_session", SENTINEL_COOKIE)
        response = client.get(
            f"/health/live?q={SENTINEL_QUERY}",
            headers={
                "X-Sentinel": SENTINEL_HEADER,
                "User-Agent": SENTINEL_UA,
            },
        )
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert response.status_code == 200
    trace_id = response.headers[TRACE_HEADER]
    records = _json_records(captured.out)
    access = [row for row in records if row.get("message_key") == "http.access"]
    assert len(access) == 1
    record = access[0]
    assert set(record) <= ALLOWED_FIELDS
    assert record["trace_id"] == trace_id
    assert record["route"] == "/health/live"
    assert record["method"] == "GET"
    assert record["status"] == 200
    dumped = json.dumps(record)
    assert SENTINEL_QUERY not in dumped
    assert "testclient" not in dumped
    assert "127.0.0.1" not in dumped
    for sentinel in SENTINELS:
        assert sentinel not in output

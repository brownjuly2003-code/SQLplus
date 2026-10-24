"""Unhandled 500 envelope, undeclared method, HTTPException mapping."""

from __future__ import annotations

import json
import re

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from sqlplus.app import TRACE_HEADER, create_app
from sqlplus.log import ALLOWED_FIELDS

SENTINEL_EXC = "s2a1-sentinel-exc"
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}
JSON_TYPE = "application/json; charset=utf-8"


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


def _app_with_boom() -> FastAPI:
    app = create_app()

    @app.get("/__test/boom")
    def boom() -> None:
        raise RuntimeError(SENTINEL_EXC)

    @app.get("/__test/http-exc/{code}")
    def http_exc(code: int) -> None:
        raise HTTPException(status_code=code)

    return app


def _client() -> TestClient:
    return TestClient(_app_with_boom(), raise_server_exceptions=False)


def test_health_live_ok_still_accepted() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"] == JSON_TYPE
    assert re.fullmatch(UUID_RE, response.headers[TRACE_HEADER])


def test_unhandled_exception_500_internal_envelope(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with _client() as client:
        capsys.readouterr()
        response = client.get("/__test/boom")
    captured = capsys.readouterr()
    output = captured.out + captured.err
    body = response.json()
    assert response.status_code == 500
    assert response.headers["content-type"] == JSON_TYPE
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "internal"
    assert body["details"] == {"message_key": "server.internal"}
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert re.fullmatch(UUID_RE, body["trace_id"])
    assert SENTINEL_EXC not in json.dumps(body)
    assert SENTINEL_EXC not in output
    assert "Traceback" not in output
    records = _json_records(captured.out)
    access = [row for row in records if row.get("status") == 500]
    assert len(access) == 1
    record = access[0]
    assert set(record) <= ALLOWED_FIELDS
    assert record["trace_id"] == body["trace_id"]
    assert record["message_key"] == "http.unhandled"
    assert record.get("error_class") == "internal"
    assert SENTINEL_EXC not in json.dumps(record)


def test_post_health_live_is_404_not_found_not_405() -> None:
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.post("/health/live")
    body = response.json()
    assert response.status_code == 404
    assert response.headers["content-type"] == JSON_TYPE
    assert "allow" not in {key.lower() for key in response.headers}
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == "not_found"
    assert isinstance(body["message"], str)
    assert isinstance(body["details"], dict)
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert re.fullmatch(UUID_RE, body["trace_id"])


@pytest.mark.parametrize(
    ("code", "status", "error_class"),
    [
        (400, 400, "invalid_request"),
        (401, 401, "unauthenticated"),
        # S12-AUTH-01: locked left the contract, a lock answers 401.
        (423, 500, "internal"),
        (404, 404, "not_found"),
        (405, 404, "not_found"),
        (403, 500, "internal"),
        (409, 500, "internal"),
        (418, 500, "internal"),
    ],
)
def test_http_exception_maps_to_envelope(
    code: int, status: int, error_class: str
) -> None:
    with _client() as client:
        response = client.get(f"/__test/http-exc/{code}")
    body = response.json()
    assert response.status_code == status
    assert response.headers["content-type"] == JSON_TYPE
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == error_class
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert "allow" not in {key.lower() for key in response.headers}

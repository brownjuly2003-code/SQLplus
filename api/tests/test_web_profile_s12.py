"""S12-WEB-01: no API response is stored by a cache or read by a foreign origin.

Every response carries `Cache-Control: no-store`: JSON data, the NDJSON and
CSV streams, envelopes before and after the session guard, health. None
carries an `Access-Control-*` header, whatever `Origin` the request names,
and a CORS preflight is an unknown route.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_export_s9a import PASSWORD, _seed, _user
from test_targets_s2c2 import _northwind_password

from sqlplus.app import TRACE_HEADER, create_app

CROSS_ORIGIN = {"Origin": "https://evil.example"}
ADMIN_LISTS = (
    "/api/v1/admin/users",
    "/api/v1/admin/connections",
    "/api/v1/admin/runs",
    "/api/v1/admin/extensions",
    "/api/v1/connections",
    "/api/v1/extensions",
)


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S9A", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="https://testserver") as value:
        yield value


def _exchange(db_url: str, client: TestClient) -> dict[str, Any]:
    """One response of each kind; every request names a foreign Origin."""
    owner = _user(db_url, "web-owner", "author")
    viewer = _user(db_url, "web-viewer")
    _user(db_url, "web-admin", "admin")
    _seed(
        db_url,
        owner_id=owner,
        slug="web-report",
        sql_text="SELECT 1::integer AS id",
        exporters=[viewer],
    )
    seen: dict[str, Any] = {}

    def get(name: str, path: str) -> Any:
        seen[name] = client.get(path, headers=CROSS_ORIGIN)
        return seen[name]

    def post(name: str, path: str, csrf: str | None = None, **body) -> Any:
        headers = dict(CROSS_ORIGIN)
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        seen[name] = client.post(path, json=body, headers=headers)
        return seen[name]

    get("me without session", "/api/v1/auth/me")
    post("bad login", "/api/v1/auth/login", login="web-viewer", password="wrong")
    post("login", "/api/v1/auth/login", login="web-viewer", password=PASSWORD)
    get("me", "/api/v1/auth/me")
    # GET /auth/csrf rotates the token: the one from login is void after it.
    csrf = get("csrf", "/api/v1/auth/csrf").json()["csrf_token"]
    get("catalog", "/api/v1/reports")
    get("report", "/api/v1/reports/web-report")
    run = post("run", "/api/v1/reports/web-report/run", csrf, parameters={})
    get("run status", f"/api/v1/runs/{run.headers[TRACE_HEADER]}")
    post("export", "/api/v1/reports/web-report/export", csrf, parameters={})
    post("run without csrf", "/api/v1/reports/web-report/run", parameters={})
    get("unknown report", "/api/v1/reports/web-missing")
    get("admin list as viewer", "/api/v1/admin/users")
    seen["preflight"] = client.options(
        "/api/v1/reports/web-report/run",
        headers={
            **CROSS_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, x-csrf-token",
        },
    )
    post("admin login", "/api/v1/auth/login", login="web-admin", password=PASSWORD)
    for path in ADMIN_LISTS:
        get(path, path)
    get("live", "/health/live")
    get("ready", "/health/ready")
    statuses = {name: response.status_code for name, response in seen.items()}
    assert statuses == {
        "me without session": 401,
        "bad login": 401,
        "login": 200,
        "me": 200,
        "csrf": 200,
        "catalog": 200,
        "report": 200,
        "run": 200,
        "run status": 200,
        "export": 200,
        "run without csrf": 403,
        # A viewer cannot tell an unknown slug from a report it may not open.
        "unknown report": 403,
        "admin list as viewer": 403,
        "preflight": 404,
        "admin login": 200,
        **{path: 200 for path in ADMIN_LISTS},
        "live": 200,
        "ready": 200,
    }
    assert seen["run"].headers["content-type"].startswith("application/x-ndjson")
    assert seen["export"].headers["content-type"].startswith("text/csv")
    assert seen["run without csrf"].json()["error_class"] == "csrf"
    assert seen["admin list as viewer"].json()["error_class"] == "denied"
    return seen


def test_every_api_response_is_no_store(db_url: str, client: TestClient) -> None:
    seen = _exchange(db_url, client)
    stored = {
        name: response.headers.get("cache-control")
        for name, response in seen.items()
        if response.headers.get("cache-control") != "no-store"
    }
    assert stored == {}


def test_no_api_response_grants_a_foreign_origin_read(
    db_url: str, client: TestClient
) -> None:
    seen = _exchange(db_url, client)
    granted = {
        name: sorted(
            header
            for header in response.headers
            if header.lower().startswith("access-control-")
        )
        for name, response in seen.items()
    }
    assert {name: headers for name, headers in granted.items() if headers} == {}
    assert seen["preflight"].json()["error_class"] == "not_found"
    assert "allow" not in seen["preflight"].headers

"""S2a3: API.md endpoint stubs, path identifier rules, OpenAPI shape."""

from __future__ import annotations

import random
import re

import pytest
from fastapi.testclient import TestClient

from sqlplus.app import TRACE_HEADER, create_app

UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}
JSON_TYPE = "application/json; charset=utf-8"
BIGINT_MAX = 9223372036854775807
UUID = "018f47e2-6d2c-7a70-8d6b-1dc93f124001"
SLUG_128 = "A" + "b_-9" * 31 + "xyz"
KIND_32 = "a" + "b_-9" * 7 + "xyz"

# One route per path-parameter kind: (method, template, parameter).
ROUTES = {
    "slug": ("GET", "/api/v1/reports/{}"),
    "revision_id": ("GET", "/api/v1/reports/r1/revisions/{}"),
    "user_id": ("PATCH", "/api/v1/admin/users/{}"),
    "connection_id": ("GET", "/api/v1/admin/connections/{}"),
    "extension_id": ("DELETE", "/api/v1/admin/extensions/{}"),
    "trace_id": ("GET", "/api/v1/runs/{}"),
    "kind": ("POST", "/api/ext/{}/v1/ask"),
}
BIGINT_PARAMS = ("revision_id", "user_id", "connection_id", "extension_id")
BIGINT_BAD = ("0", "01", "+1", "-1", "1.0", " 1", "1e3", str(BIGINT_MAX + 1), "x")
BIGINT_GOOD = ("1", "10", "123456789012345678", str(BIGINT_MAX))

MALFORMED = {
    "slug": ("-x", "_x", "a.b", "a b", "a" * 129, "ä"),
    "trace_id": (
        UUID.upper(),
        UUID.replace("-", ""),
        "{" + UUID + "}",
        UUID[:-1],
        UUID + "0",
        "g" + UUID[1:],
    ),
    "kind": ("Bad", "1ab", "_ab", "a" * 33, "a.b"),
}
WELL_FORMED = {
    "slug": ("a", "Report-1_x", "9", SLUG_128),
    "trace_id": (UUID, "00000000-0000-0000-0000-000000000000"),
    "kind": ("a", "sql_ask-2", KIND_32),
}
for _name in BIGINT_PARAMS:
    MALFORMED[_name] = BIGINT_BAD
    WELL_FORMED[_name] = BIGINT_GOOD


def _cases(table: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    return [(name, value) for name, values in table.items() for value in values]


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _url(name: str, value: str) -> tuple[str, str]:
    method, template = ROUTES[name]
    return method, template.format(value)


def _assert_envelope(response, status: int, error_class: str) -> dict:
    assert response.status_code == status
    assert response.headers["content-type"] == JSON_TYPE
    body = response.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == error_class
    assert isinstance(body["details"], dict)
    assert re.fullmatch(UUID_RE, body["trace_id"])
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert "allow" not in response.headers
    return body


@pytest.mark.parametrize(("name", "value"), _cases(WELL_FORMED))
def test_well_formed_identifier_reaches_stub(
    client: TestClient, name: str, value: str
) -> None:
    # FALSE-REJECT control: boundary values accepted by API.md must match.
    method, url = _url(name, value)
    if name in {
        "slug",
        "revision_id",
        "connection_id",
        "trace_id",
        "user_id",
        "extension_id",
        "kind",
    }:
        _assert_envelope(client.request(method, url), 401, "unauthenticated")
    else:
        body = _assert_envelope(client.request(method, url), 501, "not_implemented")
        assert body["details"] == {"message_key": "http.not_implemented"}


@pytest.mark.parametrize(("name", "value"), _cases(MALFORMED))
def test_malformed_identifier_is_unknown_route(
    client: TestClient, name: str, value: str
) -> None:
    method, url = _url(name, value)
    malformed = _assert_envelope(client.request(method, url), 404, "not_found")
    unknown = _assert_envelope(
        client.request(method, "/api/v1/__no_such_route"), 404, "not_found"
    )
    malformed.pop("trace_id")
    unknown.pop("trace_id")
    assert malformed == unknown


def _unknown_route_body(client: TestClient, method: str) -> dict:
    body = _assert_envelope(
        client.request(method, "/api/v1/__no_such_route"), 404, "not_found"
    )
    body.pop("trace_id")
    return body


@pytest.mark.parametrize(
    ("method", "url", "control"),
    [
        ("PATCH", "/api/v1/admin/users/1%0A", "/api/v1/admin/users/1"),
        ("GET", "/api/v1/reports/abc%0A", "/api/v1/reports/abc"),
        ("GET", "/api/v1/reports/abc/draft%0A", "/api/v1/reports/abc/draft"),
        ("GET", "/health/live%0A", "/health/live"),
        # Trailing slash: not an index path, and no 307 redirect.
        ("GET", "/api/v1/reports/", "/api/v1/reports"),
        ("GET", "/api/v1/reports/abc/", "/api/v1/reports/abc"),
        ("GET", "/health/live/", "/health/live"),
    ],
)
def test_trailing_newline_or_slash_is_unknown_route(
    client: TestClient, method: str, url: str, control: str
) -> None:
    response = client.request(method, url, follow_redirects=False)
    body = _assert_envelope(response, 404, "not_found")
    assert "location" not in response.headers
    body.pop("trace_id")
    assert body == _unknown_route_body(client, method)
    # FALSE-REJECT control: the index path itself still reaches its handler.
    if control == "/health/live":
        expected = 200
    elif control.endswith("/draft") or control in {
        "/api/v1/reports/abc",
        "/api/v1/reports",
        "/api/v1/admin/users/1",
    }:
        expected = 401
    else:
        expected = 501
    assert client.request(method, control).status_code == expected


def test_every_non_health_contract_row_answers_501(client: TestClient) -> None:
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo / "tools"))
    from api_index import parse_contract

    endpoints, _classes, problems = parse_contract(
        (repo / "docs" / "API.md").read_text(encoding="utf-8")
    )
    assert problems == []
    samples = {
        "slug": "r1",
        "trace_id": UUID,
        "kind": "sql_ask",
        **{name: "7" for name in BIGINT_PARAMS},
    }
    # Rows with real handlers; without a database or cookie
    # they answer their own contract error, never 501.
    implemented = {
        ("POST", "/api/ext/{kind}/v1/ask"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/extensions"): (401, "unauthenticated"),
        ("POST", "/api/v1/admin/extensions"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/extensions/{extension_id}"): (401, "unauthenticated"),
        ("PATCH", "/api/v1/admin/extensions/{extension_id}"): (401, "unauthenticated"),
        ("DELETE", "/api/v1/admin/extensions/{extension_id}"): (401, "unauthenticated"),
        ("GET", "/api/v1/extensions"): (401, "unauthenticated"),
        ("POST", "/api/v1/auth/login"): (400, "invalid_request"),
        ("POST", "/api/v1/auth/logout"): (401, "unauthenticated"),
        ("POST", "/api/v1/auth/logout-all"): (401, "unauthenticated"),
        ("GET", "/api/v1/auth/me"): (401, "unauthenticated"),
        ("GET", "/api/v1/auth/csrf"): (401, "unauthenticated"),
        ("PUT", "/api/v1/auth/password"): (401, "unauthenticated"),
        ("POST", "/api/v1/auth/password/reset"): (400, "invalid_request"),
        ("POST", "/api/v1/reports"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}/draft"): (401, "unauthenticated"),
        ("PUT", "/api/v1/reports/{slug}/draft"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/preview"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/seal"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/publish"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/retire"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}/acl"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}/acl/principals"): (
            401,
            "unauthenticated",
        ),
        ("PUT", "/api/v1/reports/{slug}/acl"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}/history"): (401, "unauthenticated"),
        ("GET", "/api/v1/reports/{slug}/revisions/{revision_id}"): (
            401,
            "unauthenticated",
        ),
        ("GET", "/api/v1/reports/{slug}/revisions/{revision_id}/diff"): (
            401,
            "unauthenticated",
        ),
        ("POST", "/api/v1/reports/{slug}/rollback"): (401, "unauthenticated"),
        ("GET", "/api/v1/connections"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/connections"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/users"): (401, "unauthenticated"),
        ("POST", "/api/v1/admin/users"): (401, "unauthenticated"),
        ("PATCH", "/api/v1/admin/users/{user_id}"): (401, "unauthenticated"),
        ("POST", "/api/v1/admin/users/{user_id}/reset-link"): (401, "unauthenticated"),
        ("POST", "/api/v1/admin/connections"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/connections/{connection_id}"): (
            401,
            "unauthenticated",
        ),
        ("PATCH", "/api/v1/admin/connections/{connection_id}"): (
            401,
            "unauthenticated",
        ),
        ("POST", "/api/v1/admin/connections/{connection_id}/test"): (
            401,
            "unauthenticated",
        ),
        ("POST", "/api/v1/admin/connections/{connection_id}/grant-audit"): (
            401,
            "unauthenticated",
        ),
        ("GET", "/api/v1/admin/connections/{connection_id}/acl"): (
            401,
            "unauthenticated",
        ),
        ("PUT", "/api/v1/admin/connections/{connection_id}/acl"): (
            401,
            "unauthenticated",
        ),
        ("POST", "/api/v1/reports/{slug}/run"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/drill"): (401, "unauthenticated"),
        ("POST", "/api/v1/reports/{slug}/export"): (401, "unauthenticated"),
        ("GET", "/api/v1/runs/{trace_id}"): (401, "unauthenticated"),
        ("GET", "/api/v1/admin/runs"): (401, "unauthenticated"),
        ("POST", "/api/v1/admin/retention/purge"): (401, "unauthenticated"),
    }
    checked = 0
    seen_implemented = set()
    for endpoint in endpoints:
        if endpoint.path.startswith("/health/"):
            continue
        url = re.sub(r"\{(\w+)\}", lambda m: samples[m[1]], endpoint.path)
        response = client.request(endpoint.method, url)
        key = (endpoint.method, endpoint.path)
        if key in implemented:
            _assert_envelope(response, *implemented[key])
            seen_implemented.add(key)
            continue
        body = _assert_envelope(response, 501, "not_implemented")
        assert body["details"] == {"message_key": "http.not_implemented"}, url
        checked += 1
    assert seen_implemented == set(implemented)
    assert checked == 0


def test_malformed_json_body_never_422(client: TestClient) -> None:
    response = client.post(
        "/api/v1/reports/r1/run",
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    _assert_envelope(response, 401, "unauthenticated")
    response = client.post("/api/v1/auth/password/reset?x=1", json=[1, 2, 3])
    body = _assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "request.invalid"}


def test_openapi_json_is_not_served(client: TestClient) -> None:
    for path in ("/openapi.json", "/docs", "/redoc"):
        _assert_envelope(client.get(path), 404, "not_found")


def test_authoring_route_writes_access_record_with_route_template(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json

    client = TestClient(create_app(), raise_server_exceptions=False)
    capsys.readouterr()
    response = client.get("/api/v1/reports/r1/revisions/7/diff")
    records = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line
    ]
    access = [r for r in records if r.get("trace_id") == response.headers[TRACE_HEADER]]
    assert len(access) == 1
    assert access[0]["status"] == 401
    assert access[0]["route"] == "/api/v1/reports/{slug}/revisions/{revision_id}/diff"


def test_openapi_has_no_validation_422_and_no_501() -> None:
    document = create_app().openapi()
    schemas = document.get("components", {}).get("schemas", {})
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas
    contract_422 = {
        ("post", f"/api/v1/reports/{{slug}}/{action}")
        for action in ("preview", "seal", "run", "drill", "export")
    }
    for path, item in document["paths"].items():
        for method, operation in item.items():
            codes = set(operation["responses"])
            assert "501" not in codes, (method, path)
            if (method, path) not in contract_422:
                assert "422" not in codes, (method, path)
            for code, response in operation["responses"].items():
                if int(code) >= 400:
                    assert response["content"] == {
                        JSON_TYPE: {
                            "schema": {"$ref": "#/components/schemas/ErrorEnvelope"}
                        }
                    }


def test_bigint_rule_matches_python_range() -> None:
    from sqlplus.routes.base import BIGINT_REGEX

    pattern = re.compile(f"(?:{BIGINT_REGEX})")
    rng = random.Random(20260919)
    samples = {str(BIGINT_MAX - d) for d in range(30)}
    samples |= {str(BIGINT_MAX + d) for d in range(1, 30)}
    samples |= {str(rng.randrange(1, 10**20)) for _ in range(5000)}
    samples |= {str(10**k) for k in range(21)} | {str(10**k - 1) for k in range(1, 21)}
    for value in samples:
        expected = 1 <= int(value) <= BIGINT_MAX
        assert (pattern.fullmatch(value) is not None) is expected, value

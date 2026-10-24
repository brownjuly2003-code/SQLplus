"""S12-WEB-01: the session cookie is __Host- prefixed and read by its exact name.

A sibling subdomain may set a cookie on the parent domain, and the browser
sends it to this host as well (cookie tossing). Under the __Host- prefix the
browser refuses such a cookie for the session name. The prefix alone is not
enough: Starlette's parser strips Unicode whitespace from a name and keeps
the last of two values, while Chromium stores a tossed name led by U+00A0 or
U+0085 and sends it as raw bytes. The server reads the Cookie fields itself:
the exact name, one value, the wire shape; anything else is no session.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_export_s9a import PASSWORD, _user

from sqlplus.app import create_app

LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
NAME = b"__Host-sqlplus_session"
COOKIE_RE = re.compile(
    r"__Host-sqlplus_session=([A-Za-z0-9_-]{43}); HttpOnly; Secure; SameSite=Lax; Path=/"
)
CLEARED = '__Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/'
# Names that must not read as the session cookie, each with a valid token.
# Chromium 153 stores the U+00A0 and U+0085 ones from a sibling subdomain
# with Domain on the parent and sends them as raw bytes.
NEAR_MISSES = {
    "old name": b"sqlplus_session",
    "U+00A0 first": b"\xa0" + NAME,
    "U+0085 first": b"\x85" + NAME,
    "U+001C first": b"\x1c" + NAME,
    "U+00A0 last": NAME + b"\xa0",
    "lower case": NAME.lower(),
    "upper case": NAME.upper(),
    "percent-encoded": b"__Host%2Dsqlplus_session",
}
Fields = Callable[[bytes, bytes], list[bytes]]
# Cookie fields built from the victim's token and the tosser's token.
TWO_VALUES: dict[str, Fields] = {
    "genuine then tossed": lambda a, b: [NAME + b"=" + a + b"; " + NAME + b"=" + b],
    "tossed then genuine": lambda a, b: [NAME + b"=" + b + b"; " + NAME + b"=" + a],
    "same value twice": lambda a, b: [NAME + b"=" + a + b"; " + NAME + b"=" + a],
    "genuine then malformed": lambda a, b: [NAME + b"=" + a + b"; " + NAME + b"=x"],
    "malformed then genuine": lambda a, b: [NAME + b"=x; " + NAME + b"=" + a],
    "one per field": lambda a, b: [NAME + b"=" + a, NAME + b"=" + b],
}
KEPT: dict[str, Fields] = {
    "alone": lambda a, b: [NAME + b"=" + a],
    "among unrelated cookies": lambda a, b: [
        b"theme=dark; " + NAME + b"=" + a + b"; lang=ru"
    ],
    "tossed U+00A0 name before": lambda a, b: [
        b"\xa0" + NAME + b"=" + b + b"; " + NAME + b"=" + a
    ],
    "tossed U+0085 name after": lambda a, b: [
        NAME + b"=" + a + b"; \x85" + NAME + b"=" + b
    ],
    "tossed old name after": lambda a, b: [NAME + b"=" + a + b"; sqlplus_session=" + b],
    "second field": lambda a, b: [b"theme=dark", NAME + b"=" + a],
}


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        _user(url, "cookie-victim")
        _user(url, "cookie-tosser")
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="https://testserver") as value:
        yield value


def _login(client: TestClient, login: str) -> tuple[bytes, str]:
    """A fresh session of `login`: its wire token and its CSRF token."""
    client.cookies.clear()
    response = client.post(LOGIN, json={"login": login, "password": PASSWORD})
    client.cookies.clear()
    assert response.status_code == 200, response.text
    lines = response.headers.get_list("set-cookie")
    assert len(lines) == 1, lines
    match = COOKIE_RE.fullmatch(lines[0])
    assert match is not None, lines[0]
    return match[1].encode("ascii"), response.json()["csrf_token"]


async def _get_me(app: Any, fields: list[bytes]) -> tuple[int, dict[str, Any]]:
    """GET /auth/me with these Cookie fields, byte for byte."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": ME,
        "raw_path": ME.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver")] + [(b"cookie", f) for f in fields],
        "client": ("testclient", 50000),
        "server": ("testserver", 443),
    }
    messages: list[dict[str, Any]] = []
    requested = False

    async def receive() -> dict[str, Any]:
        nonlocal requested
        if requested:
            return {"type": "http.disconnect"}
        requested = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    await app(scope, receive, send)
    body = b"".join(
        m.get("body", b"") for m in messages if m["type"] == "http.response.body"
    )
    return messages[0]["status"], json.loads(body)


def _me(client: TestClient, fields: list[bytes]) -> tuple[int, dict[str, Any]]:
    assert client.portal is not None
    return client.portal.call(_get_me, client.app, fields)


def test_login_sets_the_prefixed_cookie_and_logout_clears_it(
    client: TestClient,
) -> None:
    token, csrf = _login(client, "cookie-victim")
    status, body = _me(client, [NAME + b"=" + token])
    assert (status, body["login"]) == (200, "cookie-victim")
    response = client.post(
        LOGOUT,
        headers={
            "Cookie": f"__Host-sqlplus_session={token.decode()}",
            "X-CSRF-Token": csrf,
        },
    )
    assert response.status_code == 204, response.text
    assert response.headers.get_list("set-cookie") == [CLEARED]
    assert _me(client, [NAME + b"=" + token])[0] == 401


@pytest.mark.parametrize("name", NEAR_MISSES.values(), ids=NEAR_MISSES.keys())
def test_a_near_miss_name_is_no_session(client: TestClient, name: bytes) -> None:
    token, _ = _login(client, "cookie-victim")
    status, body = _me(client, [name + b"=" + token])
    assert (status, body["error_class"]) == (401, "unauthenticated")


@pytest.mark.parametrize("fields", TWO_VALUES.values(), ids=TWO_VALUES.keys())
def test_two_session_values_are_no_session(client: TestClient, fields: Fields) -> None:
    # Neither value is trusted: the server cannot tell the genuine one.
    victim, _ = _login(client, "cookie-victim")
    tosser, _ = _login(client, "cookie-tosser")
    status, body = _me(client, fields(victim, tosser))
    assert (status, body["error_class"]) == (401, "unauthenticated")


def test_a_quoted_session_value_is_no_session(client: TestClient) -> None:
    # Starlette unquotes a value; the server compares the bytes as sent.
    token, _ = _login(client, "cookie-victim")
    status, body = _me(client, [NAME + b'="' + token + b'"'])
    assert (status, body["error_class"]) == (401, "unauthenticated")


@pytest.mark.parametrize("fields", KEPT.values(), ids=KEPT.keys())
def test_the_genuine_cookie_survives_tossed_and_unrelated_ones(
    client: TestClient, fields: Fields
) -> None:
    victim, _ = _login(client, "cookie-victim")
    tosser, _ = _login(client, "cookie-tosser")
    status, body = _me(client, fields(victim, tosser))
    assert (status, body["login"]) == (200, "cookie-victim")

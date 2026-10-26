"""Review 2026-10-24, finding 9: a cross-site page cannot rotate the CSRF token.

The session cookie is SameSite=Lax, so a top-level cross-site navigation to
GET /api/v1/auth/csrf carries it, and the rotation it caused voided the
token of the open tab: its next write got one 403 csrf. A browser names the
initiator in Sec-Fetch-Site; only `same-origin` and `none` (the user typed
the address) rotate. A request without the header is no browser page and
rotates as before.
"""

from __future__ import annotations

import pytest
import test_auth_session as base
from fastapi.testclient import TestClient

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

LOGOUT = "/api/v1/auth/logout"


def _csrf(client: TestClient, cookie: str | None, *sites: str):
    client.cookies.clear()
    headers = [] if cookie is None else [("Cookie", f"__Host-sqlplus_session={cookie}")]
    headers += [("Sec-Fetch-Site", site) for site in sites]
    response = client.get(base.CSRF, headers=headers)
    client.cookies.clear()
    return response


def _csrf_hash(db_url: str) -> bytes:
    return base.sessions(db_url)[0][2]


@pytest.mark.parametrize(
    "sites",
    [
        ("cross-site",),
        ("same-site",),
        ("Same-Origin",),
        ("",),
        ("same-origin", "same-origin"),
        ("same-origin, cross-site",),
    ],
)
def test_cross_site_request_does_not_rotate(
    db_url: str, client: TestClient, sites: tuple[str, ...]
) -> None:
    base.add_user(db_url)
    login = base.do_login(client)
    cookie = base.issued_cookie(login)
    token = login.json()["csrf_token"]
    before = _csrf_hash(db_url)
    refused = _csrf(client, cookie, *sites)
    body = base.assert_envelope(refused, 403, "csrf")
    assert body["details"] == {"message_key": "auth.csrf"}
    assert "csrf_token" not in refused.text
    assert "set-cookie" not in refused.headers
    assert _csrf_hash(db_url) == before == base.sha256(token)
    # The token of the open tab still writes.
    client.cookies.clear()
    logout = client.post(
        LOGOUT,
        headers={"Cookie": f"__Host-sqlplus_session={cookie}", "X-CSRF-Token": token},
    )
    assert logout.status_code == 204, logout.text


@pytest.mark.parametrize("sites", [("same-origin",), ("none",), ()])
def test_same_origin_typed_address_and_non_browser_rotate(
    db_url: str, client: TestClient, sites: tuple[str, ...]
) -> None:
    base.add_user(db_url)
    login = base.do_login(client)
    cookie = base.issued_cookie(login)
    rotated = _csrf(client, cookie, *sites)
    assert rotated.status_code == 200, rotated.text
    token = rotated.json()["csrf_token"]
    assert token != login.json()["csrf_token"]
    assert _csrf_hash(db_url) == base.sha256(token)


def test_session_stage_answers_first(db_url: str, client: TestClient) -> None:
    base.assert_envelope(_csrf(client, None, "cross-site"), 401, "unauthenticated")

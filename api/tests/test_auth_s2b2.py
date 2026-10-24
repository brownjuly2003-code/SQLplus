"""S2b2: CSRF stage, role gate, logout/logout-all, password change, user op.

SEC-S2B-04/05/06 without the reset part (docs/specs/auth.md) on PostgreSQL 16
with a manual clock, plus the password policy (D5), the wrong-current-password
answer (D6) and the user-change service operation (docs/SECURITY.md §7.0).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, Response
from fastapi.testclient import TestClient
from psycopg_pool import AsyncConnectionPool

import sqlplus.sessions as sessions
import test_auth_session as base
from sqlplus.routes import auth as auth_routes
from sqlplus.app import UTF8JSONResponse, create_app
from sqlplus.clock import rfc3339

LOGOUT = "/api/v1/auth/logout"
LOGOUT_ALL = "/api/v1/auth/logout-all"
PASSWORD = "/api/v1/auth/password"
# Test-only route proving the role gate; never registered on the product app.
TEST_ROUTE = "/__test/s2b2/admin-only"
JSON_CT = {"Content-Type": "application/json"}
# docs/specs/auth.md: logout clears the cookie with the same attributes.
CLEAR_COOKIE = (
    '__Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/'
)
NEW_PASSWORD = "s2b2-new-sentinel-Ωmega15"
WRONG_CURRENT = "s2b2-wrong-current-Ω"

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ManualClock = base.ManualClock


def login(
    client: TestClient,
    login_name: str = base.USER_LOGIN,
    password: str = base.PASSWORD,
) -> tuple[str, str]:
    response = base.do_login(client, login=login_name, password=password)
    assert response.status_code == 200, response.text
    return base.issued_cookie(response), response.json()["csrf_token"]


def auth_request(
    client: TestClient,
    method: str,
    path: str,
    cookie: str | None = None,
    csrf: str | None = None,
    **kwargs,
):
    """One request with explicit cookie/CSRF headers, like base.get."""
    client.cookies.clear()
    headers = dict(kwargs.pop("headers", {}))
    if cookie is not None:
        headers["Cookie"] = f"__Host-sqlplus_session={cookie}"
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    response = client.request(method, path, headers=headers, **kwargs)
    client.cookies.clear()
    return response


def user_auth_row(url: str, user_id: int) -> tuple:
    return base.fetch(
        url,
        "SELECT password_hash, password_changed_at, failed_attempts, locked_until"
        " FROM app_user WHERE id = %s",
        (user_id,),
    )[0]


def service_change(
    db_url: str, clock: ManualClock, user_id: int, **changes: object
) -> None:
    """Run the user-change service operation (SECURITY §7.0) directly.

    The app pool belongs to the TestClient's event loop, so the operation
    gets its own short-lived pool in this thread's loop.
    """
    from sqlplus.users import change_user

    async def run() -> None:
        pool = AsyncConnectionPool(db_url, min_size=0, max_size=1, open=False)
        await pool.open(wait=False)
        try:
            await change_user(pool, clock, user_id, **changes)
        finally:
            await pool.close(timeout=1.0)

    asyncio.run(run())


@pytest.fixture
def role_app(db_url: str, clock: ManualClock) -> Iterator[FastAPI]:
    """A second app instance whose only extra route proves the role gate."""
    application = create_app()
    application.state.clock = clock
    application.state.passwords = base.PASSWORDS

    async def admin_only(
        principal: Annotated[
            sessions.Principal, Depends(sessions.require_role("admin"))
        ],
    ) -> Response:
        return UTF8JSONResponse({"role": principal.role})

    application.router.add_api_route(TEST_ROUTE, admin_only, methods=["GET", "POST"])
    yield application


@pytest.fixture
def role_client(role_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(
        role_app, base_url=base.BASE_URL, raise_server_exceptions=False
    ) as c:
        yield c


# --- SEC-S2B-04 / SI-11: logout and logout-all revoke cookies ---------------


def test_sec_s2b_04_logout_revokes_only_current_session(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    base.add_user(db_url)
    cookie_a, csrf_a = login(client)
    cookie_b, _ = login(client)
    clock.advance(timedelta(minutes=3))
    t_logout = clock.now

    response = auth_request(client, "POST", LOGOUT, cookie_a, csrf_a)
    assert response.status_code == 204, response.text
    assert response.content == b""
    assert response.headers.get_list("set-cookie") == [CLEAR_COOKIE]

    body = base.assert_envelope(
        base.get(client, base.ME, cookie_a), 401, "unauthenticated"
    )
    assert body["details"] == {"message_key": "auth.unauthenticated"}
    assert base.get(client, base.ME, cookie_b).status_code == 200
    rows = base.sessions(db_url)
    assert rows[0][1] == base.sha256(cookie_a)
    assert rows[0][7] == t_logout
    assert rows[1][7] is None


def test_sec_s2b_04_logout_all_revokes_every_session(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    base.add_user(db_url)
    cookie_a, _ = login(client)
    cookie_b, csrf_b = login(client)
    cookie_c, _ = login(client)
    clock.advance(timedelta(minutes=3))
    t_logout = clock.now

    response = auth_request(client, "POST", LOGOUT_ALL, cookie_b, csrf_b)
    assert response.status_code == 204, response.text
    assert response.content == b""
    assert response.headers.get_list("set-cookie") == [CLEAR_COOKIE]

    for cookie in (cookie_a, cookie_b, cookie_c):
        base.assert_envelope(base.get(client, base.ME, cookie), 401, "unauthenticated")
    assert [row[7] for row in base.sessions(db_url)] == [t_logout] * 3


# --- SEC-S2B-06 / SI-12 and UX-8 step 2: the CSRF stage ----------------------


def test_sec_s2b_06_csrf_stage_on_auth_mutator(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    base.add_user(db_url)
    cookie_a, csrf_a = login(client)
    cookie_b, csrf_b = login(client)
    clock.advance(timedelta(minutes=5))
    before = base.sessions(db_url)

    # No token: 403 csrf; this 403 proves nothing about any ACL.
    body = base.assert_envelope(
        auth_request(client, "POST", LOGOUT, cookie_a, None), 403, "csrf"
    )
    assert body["details"] == {"message_key": "auth.csrf"}
    # A token of the user's other session is equally foreign, on both
    # auth mutators.
    base.assert_envelope(
        auth_request(client, "POST", LOGOUT, cookie_a, csrf_b), 403, "csrf"
    )
    base.assert_envelope(
        auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie_b,
            None,
            json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
        ),
        403,
        "csrf",
    )

    # Neither failure refreshed the idle window nor revoked anything.
    assert base.sessions(db_url) == before
    assert base.get(client, base.ME, cookie_a).status_code == 200

    # Positive control: the session's own token succeeds.
    response = auth_request(client, "POST", LOGOUT, cookie_a, csrf_a)
    assert response.status_code == 204
    assert response.headers.get_list("set-cookie") == [CLEAR_COOKIE]
    base.assert_envelope(base.get(client, base.ME, cookie_a), 401, "unauthenticated")


def test_password_guard_order_precedes_body(db_url: str, client: TestClient) -> None:
    base.add_user(db_url)
    cookie, _ = login(client)
    malformed = b'{"current_password": "x"'
    # No session: 401 before the body is considered.
    base.assert_envelope(
        auth_request(
            client, "PUT", PASSWORD, None, None, content=malformed, headers=JSON_CT
        ),
        401,
        "unauthenticated",
    )
    # A session without CSRF: 403 csrf before the body is parsed.
    base.assert_envelope(
        auth_request(
            client, "PUT", PASSWORD, cookie, None, content=malformed, headers=JSON_CT
        ),
        403,
        "csrf",
    )


# --- SEC-S2B-05 without the reset part: password change ----------------------


def test_sec_s2b_05_password_change_revokes_all_and_reissues(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie_a, csrf_a = login(client)
    cookie_b, _ = login(client)
    clock.advance(timedelta(minutes=5))
    t_change = clock.now

    response = auth_request(
        client,
        "PUT",
        PASSWORD,
        cookie_a,
        csrf_a,
        json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"user", "csrf_token", "session_expires_at", "idle_expires_at"}
    assert body["user"] == {
        "user_id": str(user_id),
        "login": base.USER_LOGIN,
        "display_name": "Alice Example",
        "role": "author",
    }
    assert body["session_expires_at"] == rfc3339(t_change + base.ABSOLUTE)
    assert body["idle_expires_at"] == rfc3339(t_change + base.IDLE)
    new_cookie = base.issued_cookie(response)
    new_csrf = body["csrf_token"]
    assert new_cookie not in (cookie_a, cookie_b)

    # Every old session of the user is revoked, the current one included.
    base.assert_envelope(base.get(client, base.ME, cookie_a), 401, "unauthenticated")
    base.assert_envelope(base.get(client, base.ME, cookie_b), 401, "unauthenticated")
    rows = base.sessions(db_url)
    assert len(rows) == 3
    assert rows[0][1] == base.sha256(cookie_a)
    assert rows[1][1] == base.sha256(cookie_b)
    assert rows[0][7] == t_change
    assert rows[1][7] == t_change
    fresh = rows[2]
    assert fresh[7] is None
    assert fresh[1] == base.sha256(new_cookie)
    assert fresh[2] == base.sha256(new_csrf)
    assert fresh[3] == fresh[4] == t_change
    assert fresh[5] == t_change + base.ABSOLUTE
    assert fresh[6] == t_change + base.IDLE

    encoded, changed_at, _attempts, _locked = user_auth_row(db_url, user_id)
    assert changed_at == t_change
    assert base.PASSWORDS.verify(encoded, NEW_PASSWORD)
    assert not base.PASSWORDS.verify(encoded, base.PASSWORD)

    # The browser that changed the password keeps working; the old one logs
    # in only with the new password.
    assert base.get(client, base.ME, new_cookie).status_code == 200
    base.assert_envelope(base.do_login(client), 401, "unauthenticated")
    assert base.do_login(client, password=NEW_PASSWORD).status_code == 200


def test_wrong_current_password_is_400_and_changes_nothing(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie, csrf = login(client)
    before_row = user_auth_row(db_url, user_id)
    before = base.sessions(db_url)
    clock.advance(timedelta(minutes=5))

    body = base.assert_envelope(
        auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie,
            csrf,
            json={
                "current_password": WRONG_CURRENT,
                "new_password": NEW_PASSWORD,
            },
        ),
        400,
        "invalid_request",
    )
    assert body["details"] == {"message_key": "auth.current_password_invalid"}
    assert user_auth_row(db_url, user_id) == before_row
    assert base.sessions(db_url) == before
    # Decision D6: a 400, not a 401 — the session survives.
    assert base.get(client, base.ME, cookie).status_code == 200


def test_empty_current_password_is_wrong_current_password_not_malformed(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    # F-S2b2-8: an empty current_password is a wrong current password (D6),
    # not a malformed DTO.
    user_id = base.add_user(db_url)
    cookie, csrf = login(client)
    before_row = user_auth_row(db_url, user_id)
    before = base.sessions(db_url)
    clock.advance(timedelta(minutes=5))

    body = base.assert_envelope(
        auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie,
            csrf,
            json={"current_password": "", "new_password": NEW_PASSWORD},
        ),
        400,
        "invalid_request",
    )
    assert body["details"] == {"message_key": "auth.current_password_invalid"}
    assert user_auth_row(db_url, user_id) == before_row
    assert base.sessions(db_url) == before
    assert base.get(client, base.ME, cookie).status_code == 200


def test_over_long_current_password_is_wrong_current_password(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    # F-S2b2-8 addendum: a current_password longer than the policy maximum
    # can never be the stored password, so it is a wrong current password
    # (D6), not a malformed DTO.
    user_id = base.add_user(db_url)
    cookie, csrf = login(client)
    before_row = user_auth_row(db_url, user_id)
    before = base.sessions(db_url)
    clock.advance(timedelta(minutes=5))

    body = base.assert_envelope(
        auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie,
            csrf,
            json={"current_password": "w" * 1025, "new_password": NEW_PASSWORD},
        ),
        400,
        "invalid_request",
    )
    assert body["details"] == {"message_key": "auth.current_password_invalid"}
    assert user_auth_row(db_url, user_id) == before_row
    assert base.sessions(db_url) == before
    assert base.get(client, base.ME, cookie).status_code == 200


def test_password_change_cannot_overtake_concurrent_logout_all(
    db_url: str,
    client: TestClient,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F-S2b2-7: the guard ran before the handler, so the identity
    # transaction must re-lock and re-verify the presented session.
    user_id = base.add_user(db_url)
    cookie_a, csrf_a = login(client)  # the delayed password change
    cookie_b, csrf_b = login(client)  # the logout-all
    clock.advance(timedelta(minutes=5))
    before_row = user_auth_row(db_url, user_id)
    t_logout = clock.now

    # Park the PUT after its session/CSRF stages, before the identity
    # transaction, holding no database connection while logout-all commits.
    real_read = auth_routes.read_strict_body
    started = threading.Event()
    release = threading.Event()

    async def parked_read(request, model):
        if request.method == "PUT" and request.url.path == PASSWORD:
            started.set()
            deadline = time.monotonic() + 30.0
            while not release.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
        return await real_read(request, model)

    monkeypatch.setattr(auth_routes, "read_strict_body", parked_read)
    outcome: dict[str, Response] = {}

    def delayed_change() -> None:
        outcome["response"] = auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie_a,
            csrf_a,
            json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
        )

    delayed = threading.Thread(target=delayed_change)
    delayed.start()
    assert started.wait(timeout=30.0), "the delayed PUT never reached its body"

    response = auth_request(client, "POST", LOGOUT_ALL, cookie_b, csrf_b)
    assert response.status_code == 204, response.text
    assert response.headers.get_list("set-cookie") == [CLEAR_COOKIE]

    release.set()
    delayed.join(timeout=30.0)
    assert not delayed.is_alive()

    # The session was revoked before the identity transaction saw it.
    base.assert_envelope(outcome["response"], 401, "unauthenticated")
    rows = base.sessions(db_url)
    assert len(rows) == 2  # nothing reissued
    assert [row[7] for row in rows] == [t_logout, t_logout]
    assert user_auth_row(db_url, user_id) == before_row
    assert base.PASSWORDS.verify(before_row[0], base.PASSWORD)
    assert not base.PASSWORDS.verify(before_row[0], NEW_PASSWORD)
    for cookie in (cookie_a, cookie_b):
        base.assert_envelope(base.get(client, base.ME, cookie), 401, "unauthenticated")
    # The old password still logs in; the new one was never set.
    assert base.do_login(client).status_code == 200
    base.assert_envelope(
        base.do_login(client, password=NEW_PASSWORD), 401, "unauthenticated"
    )


@pytest.mark.parametrize("new_password", ["", "a" * 14], ids=["empty", "fourteen"])
def test_password_policy_rejects_short_password_without_changing_session(
    db_url: str, client: TestClient, clock: ManualClock, new_password: str
) -> None:
    user_id = base.add_user(db_url)
    cookie, csrf = login(client)
    before_row = user_auth_row(db_url, user_id)
    before_sessions = base.sessions(db_url)
    clock.advance(timedelta(minutes=5))

    body = base.assert_envelope(
        auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie,
            csrf,
            json={"current_password": base.PASSWORD, "new_password": new_password},
        ),
        400,
        "invalid_request",
    )
    assert body["details"] == {"message_key": "auth.password_policy"}
    assert user_auth_row(db_url, user_id) == before_row
    assert base.sessions(db_url) == before_sessions
    assert base.get(client, base.ME, cookie).status_code == 200


def test_password_policy_false_reject_control(db_url: str, client: TestClient) -> None:
    # FALSE-REJECT CONTROL: exactly 15, exactly 1024 characters and
    # non-ASCII passwords are valid reference inputs.
    base.add_user(db_url)
    cookie, csrf = login(client)
    current = base.PASSWORD
    for new_password in ("a" * 15, "Ω" * 15, "p" * 1023 + "Ω"):
        assert len(new_password) in (15, 1024)
        response = auth_request(
            client,
            "PUT",
            PASSWORD,
            cookie,
            csrf,
            json={"current_password": current, "new_password": new_password},
        )
        assert response.status_code == 200, (len(new_password), response.text)
        cookie = base.issued_cookie(response)
        csrf = response.json()["csrf_token"]
        current = new_password
    assert base.do_login(client, password=current).status_code == 200


STRICT_BODIES = {
    "unknown_field": {
        "current_password": base.PASSWORD,
        "new_password": NEW_PASSWORD,
        "remember": True,
    },
    "missing_field": {"current_password": base.PASSWORD},
    "non_string_password": {
        "current_password": base.PASSWORD,
        "new_password": 1234567890123456,
    },
    "array": [base.PASSWORD, NEW_PASSWORD],
}


@pytest.mark.parametrize("case", sorted(STRICT_BODIES))
def test_password_strict_body_is_400_never_422(
    db_url: str, client: TestClient, case: str
) -> None:
    base.add_user(db_url)
    cookie, csrf = login(client)
    response = auth_request(
        client, "PUT", PASSWORD, cookie, csrf, json=STRICT_BODIES[case]
    )
    body = base.assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "request.invalid"}
    assert NEW_PASSWORD not in response.text
    assert base.PASSWORD not in response.text
    assert base.get(client, base.ME, cookie).status_code == 200


# --- SEC-S2B-05 without the reset part: the user-change service op -----------


def test_service_role_change_revokes_all_sessions(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie_a, _ = login(client)
    cookie_b, _ = login(client)
    clock.advance(timedelta(minutes=2))
    t_change = clock.now

    service_change(db_url, clock, user_id, role="viewer")

    assert (
        base.fetch(db_url, "SELECT role FROM app_user WHERE id = %s", (user_id,))[0][0]
        == "viewer"
    )
    base.assert_envelope(base.get(client, base.ME, cookie_a), 401, "unauthenticated")
    base.assert_envelope(base.get(client, base.ME, cookie_b), 401, "unauthenticated")
    assert [row[7] for row in base.sessions(db_url)] == [t_change, t_change]


def test_service_deactivation_revokes_all_sessions(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie_a, _ = login(client)
    cookie_b, _ = login(client)
    clock.advance(timedelta(minutes=2))
    t_off = clock.now

    service_change(db_url, clock, user_id, is_active=False)

    assert (
        base.fetch(db_url, "SELECT is_active FROM app_user WHERE id = %s", (user_id,))[
            0
        ][0]
        is False
    )
    base.assert_envelope(base.get(client, base.ME, cookie_a), 401, "unauthenticated")
    base.assert_envelope(base.get(client, base.ME, cookie_b), 401, "unauthenticated")
    assert [row[7] for row in base.sessions(db_url)] == [t_off, t_off]


def test_service_reactivation_revives_nothing_and_noop_revokes_nothing(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie_a, _ = login(client)
    clock.advance(timedelta(minutes=1))
    t_off = clock.now
    service_change(db_url, clock, user_id, is_active=False)
    clock.advance(timedelta(minutes=1))
    service_change(db_url, clock, user_id, is_active=True)

    # Reactivation revives nothing and revokes nothing.
    base.assert_envelope(base.get(client, base.ME, cookie_a), 401, "unauthenticated")
    assert base.sessions(db_url)[0][7] == t_off

    # The active user can log in again; unchanged values are no-ops.
    cookie_c, _ = login(client)
    assert base.get(client, base.ME, cookie_c).status_code == 200
    service_change(db_url, clock, user_id, is_active=True)
    service_change(db_url, clock, user_id, role="author")
    assert base.get(client, base.ME, cookie_c).status_code == 200
    assert [row[7] for row in base.sessions(db_url)] == [t_off, None]


# --- Role gate on a test-only route ------------------------------------------


def test_role_gate_admin_author_viewer(
    db_url: str, role_client: TestClient, clock: ManualClock
) -> None:
    base.add_user(db_url, "gate-admin", role="admin")
    base.add_user(db_url, "gate-author", role="author")
    base.add_user(db_url, "gate-viewer", role="viewer")
    admin = login(role_client, "gate-admin")
    author = login(role_client, "gate-author")
    viewer = login(role_client, "gate-viewer")

    response = base.get(role_client, TEST_ROUTE, admin[0])
    assert response.status_code == 200, response.text
    assert response.json() == {"role": "admin"}
    for cookie, _ in (author, viewer):
        before = next(
            row for row in base.sessions(db_url) if row[1] == base.sha256(cookie)
        )
        clock.advance(timedelta(minutes=5))
        body = base.assert_envelope(
            base.get(role_client, TEST_ROUTE, cookie), 403, "denied"
        )
        assert body["details"] == {"message_key": "auth.denied"}
        after = next(
            row for row in base.sessions(db_url) if row[1] == base.sha256(cookie)
        )
        assert after == before


def test_csrf_failure_wins_over_role_failure(
    db_url: str, role_client: TestClient
) -> None:
    base.add_user(db_url, "gate-author", role="author")
    cookie, csrf = login(role_client, "gate-author")
    base.add_user(db_url, "gate-admin", role="admin")
    admin = login(role_client, "gate-admin")

    # Without a token the CSRF stage answers before the role gate runs.
    body = base.assert_envelope(
        auth_request(role_client, "POST", TEST_ROUTE, cookie, None), 403, "csrf"
    )
    assert body["details"] == {"message_key": "auth.csrf"}
    # With its own token the session passes CSRF and the role gate denies.
    body = base.assert_envelope(
        auth_request(role_client, "POST", TEST_ROUTE, cookie, csrf), 403, "denied"
    )
    assert body["details"] == {"message_key": "auth.denied"}
    # Positive control: admin passes both stages.
    response = auth_request(role_client, "POST", TEST_ROUTE, admin[0], admin[1])
    assert response.status_code == 200, response.text


def test_production_app_has_no_test_only_route(db_url: str, client: TestClient) -> None:
    base.add_user(db_url, "gate-admin", role="admin")
    cookie, csrf = login(client, "gate-admin")
    base.assert_envelope(base.get(client, TEST_ROUTE, cookie), 404, "not_found")
    base.assert_envelope(
        auth_request(client, "POST", TEST_ROUTE, cookie, csrf), 404, "not_found"
    )


# --- Sentinels ---------------------------------------------------------------


def test_s2b2_sentinels_absent_from_bodies_and_logs(
    db_url: str,
    app: FastAPI,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    base.add_user(db_url)
    with TestClient(app, base_url=base.BASE_URL) as scoped:
        capsys.readouterr()
        first = base.do_login(client=scoped)
        assert first.status_code == 200
        cookie_a = base.issued_cookie(first)
        csrf_a = first.json()["csrf_token"]

        changed = auth_request(
            scoped,
            "PUT",
            PASSWORD,
            cookie_a,
            csrf_a,
            json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert changed.status_code == 200, changed.text
        cookie_new = base.issued_cookie(changed)
        csrf_new = changed.json()["csrf_token"]

        wrong = auth_request(
            scoped,
            "PUT",
            PASSWORD,
            cookie_new,
            csrf_new,
            json={
                "current_password": WRONG_CURRENT,
                "new_password": NEW_PASSWORD,
            },
        )
        body = base.assert_envelope(wrong, 400, "invalid_request")
        assert body["details"] == {"message_key": "auth.current_password_invalid"}

        logged_out = auth_request(scoped, "POST", LOGOUT, cookie_new, csrf_new)
        assert logged_out.status_code == 204
        revoked = base.get(scoped, base.ME, cookie_a)

    output = capsys.readouterr()
    logs = output.out + output.err + caplog.text
    records = [json.loads(line) for line in output.out.splitlines() if line]
    assert {record["message_key"] for record in records} >= {"http.access"}
    for sentinel in (base.PASSWORD, NEW_PASSWORD, WRONG_CURRENT):
        assert sentinel not in logs
    for sentinel in (cookie_a, cookie_new, csrf_a, csrf_new):
        assert sentinel not in logs

    # Bodies: sentinels stay out of everything except the allowed token
    # fields and Set-Cookie.
    assert base.PASSWORD not in first.text
    assert NEW_PASSWORD not in changed.text
    assert cookie_a not in changed.text and cookie_new not in changed.text
    assert csrf_a not in changed.text
    assert logged_out.content == b""
    for response in (first, changed, wrong, revoked, logged_out):
        for sentinel in (base.PASSWORD, NEW_PASSWORD, WRONG_CURRENT):
            assert sentinel not in response.text

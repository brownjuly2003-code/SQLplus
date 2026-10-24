"""S12-AUTH-02: no revoked identity passes the guard after its commit.

Races of an accepted request against CSRF rotation, logout-all, password and
role change and deactivation, and replays of old cookies and reset links, on
PostgreSQL 16 with a manual clock. A request is held at the guard's last
step, the idle refresh, which is the first one under the session row lock:
whatever commits while it is held must decide the request.

Reuses the fixtures and helpers of test_auth_session without re-collecting
its tests.
"""

from __future__ import annotations

import threading
from urllib.parse import unquote, urlsplit

import anyio
import pytest
import test_auth_reset_s2b3 as resets
import test_auth_session as base
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sqlplus import sessions
from sqlplus.routes import auth as auth_routes

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

USERS = "/api/v1/admin/users"
RESET = "/api/v1/auth/password/reset"
LOGOUT = "/api/v1/auth/logout"
LOGOUT_ALL = "/api/v1/auth/logout-all"
PASSWORD = "/api/v1/auth/password"
ADMIN_LOGIN = "root.s12"
ORIGIN = "https://reports.example.test"
NEW_PASSWORD = "s12-auth02-new-password-Ωmega"


def send(client: TestClient, method: str, path: str, headers: dict, **kwargs):
    """One request with exactly these headers: the cookie jar stays empty."""
    client.cookies.clear()
    response = client.request(method, path, headers=headers, **kwargs)
    client.cookies.clear()
    return response


def auth(client: TestClient, login: str = base.USER_LOGIN) -> dict[str, str]:
    response = base.do_login(client, login)
    assert response.status_code == 200, response.text
    return {
        "Cookie": f"__Host-sqlplus_session={base.issued_cookie(response)}",
        "X-CSRF-Token": response.json()["csrf_token"],
    }


def cookie_only(headers: dict[str, str]) -> dict[str, str]:
    return {"Cookie": headers["Cookie"]}


@pytest.fixture
def admin(db_url: str, client: TestClient, app: FastAPI) -> dict[str, str]:
    app.state.settings = app.state.settings.model_copy(update={"public_origin": ORIGIN})
    base.add_user(db_url, ADMIN_LOGIN, role="admin")
    return auth(client, ADMIN_LOGIN)


def reset_link(
    client: TestClient, admin: dict[str, str], user_id: int, lifetime: int = 900
) -> str:
    response = send(
        client,
        "POST",
        f"{USERS}/{user_id}/reset-link",
        admin,
        json={"expires_in_seconds": lifetime},
    )
    assert response.status_code == 201, response.text
    fragment = urlsplit(response.json()["reset_url"]).fragment
    return unquote(fragment.removeprefix("reset_token="))


def set_active(
    client: TestClient, admin: dict[str, str], user_id: int, active: bool
) -> None:
    response = send(
        client, "PATCH", f"{USERS}/{user_id}", admin, json={"is_active": active}
    )
    assert response.status_code == 200, response.text


def reset(client: TestClient, token: str):
    return send(
        client, "POST", RESET, {}, json={"token": token, "new_password": NEW_PASSWORD}
    )


def assert_reset_refused(response) -> None:
    body = base.assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "auth.reset_token_invalid"}


class HeldRefresh:
    """Holds the idle refresh of one request path in a worker thread.

    By then the session stage has accepted the cookie and the CSRF stage the
    header, both against the row as the session stage read it. The hold
    runs in a worker thread, so the event loop serves the requests the test
    makes meanwhile.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
        self.path = path
        self.reached = threading.Event()
        self.release = threading.Event()
        self._refresh = sessions._refresh_idle
        monkeypatch.setattr(sessions, "_refresh_idle", self)

    async def __call__(self, request, principal) -> None:
        if request.url.path == self.path and not self.reached.is_set():
            self.reached.set()
            await anyio.to_thread.run_sync(self.release.wait, 30)
        await self._refresh(request, principal)


def held_request(
    client: TestClient, held: HeldRefresh, method: str, headers: dict
) -> tuple[threading.Thread, list]:
    result: list = []
    thread = threading.Thread(
        target=lambda: result.append(send(client, method, held.path, headers))
    )
    thread.start()
    assert held.reached.wait(30), "the request never reached its refresh"
    return thread, result


def finish(held: HeldRefresh, thread: threading.Thread, result: list):
    held.release.set()
    thread.join(timeout=30)
    assert not thread.is_alive()
    return result[0]


# --- CSRF rotation -----------------------------------------------------------


def role_of(db_url: str, user_id: int) -> str:
    rows = base.fetch(db_url, "SELECT role FROM app_user WHERE id = %s", (user_id,))
    return rows[0][0]


def test_csrf_rotated_during_the_guard_refuses_the_old_token(
    db_url: str,
    client: TestClient,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An admin route has no session lock of its own: the guard's refresh is
    # the only place that can see the rotation.
    user_id = base.add_user(db_url)
    held = HeldRefresh(monkeypatch, f"{USERS}/{user_id}")
    result: list = []
    thread = threading.Thread(
        target=lambda: result.append(
            send(client, "PATCH", held.path, admin, json={"role": "viewer"})
        )
    )
    thread.start()
    try:
        assert held.reached.wait(30), "the request never reached its refresh"
        rotated = send(client, "GET", base.CSRF, cookie_only(admin))
        assert rotated.status_code == 200, rotated.text
    finally:
        response = finish(held, thread, result)
    body = base.assert_envelope(response, 403, "csrf")
    assert body["details"] == {"message_key": "auth.csrf"}
    assert role_of(db_url, user_id) == "author"
    # Nothing was revoked: the session goes on with the new token only.
    fresh = dict(admin, **{"X-CSRF-Token": rotated.json()["csrf_token"]})
    response = send(client, "PATCH", held.path, fresh, json={"role": "viewer"})
    assert response.status_code == 200, response.text
    assert role_of(db_url, user_id) == "viewer"


def hold_after_guard(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> tuple[threading.Event, threading.Event]:
    """Hold one request after its guard, before its handler's transaction."""
    reached = threading.Event()
    release = threading.Event()

    async def hold(request) -> None:
        if request.url.path == path and not reached.is_set():
            reached.set()
            await anyio.to_thread.run_sync(release.wait, 30)

    if path == PASSWORD:
        # PUT /auth/password runs the session stages without the refresh,
        # then reads its body.
        read_body = auth_routes.read_strict_body

        async def read_then_hold(request, model):
            body = await read_body(request, model)
            await hold(request)
            return body

        monkeypatch.setattr(auth_routes, "read_strict_body", read_then_hold)
    else:
        refresh = sessions._refresh_idle

        async def refresh_then_hold(request, principal) -> None:
            await refresh(request, principal)
            await hold(request)

        monkeypatch.setattr(sessions, "_refresh_idle", refresh_then_hold)
    return reached, release


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        pytest.param("POST", LOGOUT, None, id="logout"),
        pytest.param("POST", LOGOUT_ALL, None, id="logout-all"),
        pytest.param(
            "PUT",
            PASSWORD,
            {"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
            id="password-change",
        ),
    ],
)
def test_csrf_rotated_before_the_handler_refuses_the_old_token(
    db_url: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    # The auth handlers lock the session row again in their own transaction;
    # a rotation that commits after the guard must decide there as well.
    base.add_user(db_url)
    headers = auth(client)
    reached, release = hold_after_guard(monkeypatch, path)
    result: list = []
    thread = threading.Thread(
        target=lambda: result.append(send(client, method, path, headers, json=body))
    )
    thread.start()
    try:
        assert reached.wait(30), "the request never passed its guard"
        rotated = send(client, "GET", base.CSRF, cookie_only(headers))
        assert rotated.status_code == 200, rotated.text
    finally:
        release.set()
        thread.join(timeout=30)
    assert not thread.is_alive()
    base.assert_envelope(result[0], 403, "csrf")
    # Nothing changed: the session lives on and the password is the old one.
    assert send(client, "GET", base.ME, cookie_only(headers)).status_code == 200
    assert base.do_login(client).status_code == 200


# --- Revocation while a request is in flight ---------------------------------


def _logout_all(client, db_url, admin, other, user_id) -> None:
    assert send(client, "POST", LOGOUT_ALL, other).status_code == 204


def _password_change(client, db_url, admin, other, user_id) -> None:
    response = send(
        client,
        "PUT",
        PASSWORD,
        other,
        json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 200, response.text


def _role_change(client, db_url, admin, other, user_id) -> None:
    response = send(
        client, "PATCH", f"{USERS}/{user_id}", admin, json={"role": "viewer"}
    )
    assert response.status_code == 200, response.text


def _deactivation(client, db_url, admin, other, user_id) -> None:
    set_active(client, admin, user_id, False)


@pytest.mark.parametrize(
    "revoke",
    [
        pytest.param(_logout_all, id="logout-all"),
        pytest.param(_password_change, id="password-change"),
        pytest.param(_role_change, id="role-change"),
        pytest.param(_deactivation, id="deactivation"),
    ],
)
def test_revocation_during_a_request_refuses_it(
    db_url: str,
    client: TestClient,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    revoke,
) -> None:
    user_id = base.add_user(db_url)
    held_session = auth(client)
    other = auth(client)
    held = HeldRefresh(monkeypatch, base.ME)
    thread, result = held_request(client, held, "GET", cookie_only(held_session))
    try:
        revoke(client, db_url, admin, other, user_id)
    finally:
        response = finish(held, thread, result)
    base.assert_envelope(response, 401, "unauthenticated")
    # The refused request refreshed nothing, and the cookie stays dead.
    base.assert_envelope(
        send(client, "GET", base.ME, cookie_only(held_session)), 401, "unauthenticated"
    )


# --- Reset links ---------------------------------------------------------------


def test_reactivation_does_not_revive_an_earlier_reset_link(
    db_url: str, client: TestClient, admin: dict[str, str]
) -> None:
    user_id = base.add_user(db_url)
    earlier = reset_link(client, admin, user_id)
    set_active(client, admin, user_id, False)
    assert_reset_refused(reset(client, earlier))
    set_active(client, admin, user_id, True)
    assert_reset_refused(reset(client, earlier))
    assert base.do_login(client).status_code == 200


def test_link_issued_while_inactive_works_after_reactivation(
    db_url: str, client: TestClient, admin: dict[str, str]
) -> None:
    # FALSE-REJECT control: the admin may issue the link before reactivating.
    user_id = base.add_user(db_url)
    set_active(client, admin, user_id, False)
    later = reset_link(client, admin, user_id)
    assert_reset_refused(reset(client, later))
    set_active(client, admin, user_id, True)
    assert reset(client, later).status_code == 204
    assert base.do_login(client, password=NEW_PASSWORD).status_code == 200


def test_role_change_keeps_the_reset_link(
    db_url: str, client: TestClient, admin: dict[str, str]
) -> None:
    # FALSE-REJECT control: only a deactivation retires the links.
    user_id = base.add_user(db_url)
    link = reset_link(client, admin, user_id)
    response = send(
        client, "PATCH", f"{USERS}/{user_id}", admin, json={"role": "viewer"}
    )
    assert response.status_code == 200, response.text
    assert reset(client, link).status_code == 204


def test_revoke_all_retires_every_reset_link(
    db_url: str,
    client: TestClient,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Incident response: links an intruder minted through an admin session
    # must not outlive `sqlplus sessions revoke-all`.
    user_id = base.add_user(db_url)
    links = [reset_link(client, admin, user_id, lifetime) for lifetime in (900, 3600)]
    code, out, err = resets.run_cli(["sessions", "revoke-all"], monkeypatch)
    assert (code, err) == (0, ""), err
    assert out == "1\n"  # the session of the admin fixture
    for link in links:
        assert_reset_refused(reset(client, link))
    # A link issued after the revocation works.
    later = reset_link(client, auth(client, ADMIN_LOGIN), user_id)
    assert reset(client, later).status_code == 204


def _nothing(client, db_url, monkeypatch) -> None:
    pass


def _revoke_all(client, db_url, monkeypatch) -> None:
    code, _out, err = resets.run_cli(["sessions", "revoke-all"], monkeypatch)
    assert (code, err) == (0, ""), err


def _admin_deactivation(client, db_url, monkeypatch) -> None:
    base.add_user(db_url, "root2.s12", role="admin")
    rows = base.fetch(
        db_url, "SELECT id FROM app_user WHERE login = %s", (ADMIN_LOGIN,)
    )
    set_active(client, auth(client, "root2.s12"), rows[0][0], False)


@pytest.mark.parametrize(
    ("revoke", "status"),
    [
        pytest.param(_nothing, 201, id="control"),
        pytest.param(_revoke_all, 401, id="revoke-all"),
        pytest.param(_admin_deactivation, 401, id="admin-deactivation"),
    ],
)
def test_reset_link_held_past_the_guard_is_not_minted_after_revocation(
    db_url: str,
    client: TestClient,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    revoke,
    status: int,
) -> None:
    # A link is invisible once issued: one minted by a request the guard
    # accepted just before the revocation would outlive it unseen.
    user_id = base.add_user(db_url)
    path = f"{USERS}/{user_id}/reset-link"
    reached, release = hold_after_guard(monkeypatch, path)
    result: list = []
    thread = threading.Thread(
        target=lambda: result.append(
            send(client, "POST", path, admin, json={"expires_in_seconds": 900})
        )
    )
    thread.start()
    try:
        assert reached.wait(30), "the request never passed its guard"
        revoke(client, db_url, monkeypatch)
    finally:
        release.set()
        thread.join(timeout=30)
    assert not thread.is_alive()
    response = result[0]
    assert response.status_code == status, response.text
    if status == 201:
        fragment = urlsplit(response.json()["reset_url"]).fragment
        token = unquote(fragment.removeprefix("reset_token="))
        assert reset(client, token).status_code == 204
    else:
        base.assert_envelope(response, 401, "unauthenticated")


def test_one_link_used_twice_at_once_resets_once(
    db_url: str, client: TestClient, admin: dict[str, str]
) -> None:
    user_id = base.add_user(db_url)
    token = reset_link(client, admin, user_id)
    barrier = threading.Barrier(2)
    results: list = []
    guard = threading.Lock()

    def attempt(password: str) -> None:
        barrier.wait()
        response = send(
            client, "POST", RESET, {}, json={"token": token, "new_password": password}
        )
        with guard:
            results.append((response.status_code, password, response))

    passwords = [NEW_PASSWORD, NEW_PASSWORD + "-rival"]
    threads = [threading.Thread(target=attempt, args=(p,)) for p in passwords]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(code for code, _, _ in results) == [204, 400]
    loser = next(r for code, _, r in results if code == 400)
    assert_reset_refused(loser)
    winner = next(p for code, p, _ in results if code == 204)
    for password in passwords:
        status = base.do_login(client, password=password).status_code
        assert status == (200 if password == winner else 401)
    assert_reset_refused(reset(client, token))

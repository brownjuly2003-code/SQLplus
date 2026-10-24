"""S12-AUTH-01: login gives no hint whether a login exists.

A lock answers the same 401 as a wrong password and an unknown login, every
attempt runs exactly one Argon2 verify, and Argon2 runs without the user row
lock, so parallel attempts on a known login do not queue where those on an
unknown one would not. The attempt is counted before Argon2; the session is
issued only if the verified hash is still current.

Reuses the fixtures and helpers of test_auth_session without re-collecting
its tests.
"""

from __future__ import annotations

import threading
from datetime import timedelta

import psycopg
import pytest
import test_auth_session as base
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sqlplus.passwords import Passwords

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ManualClock = base.ManualClock
UNKNOWN = "no-such-login-s12"
LOCK = timedelta(minutes=15)


def stripped(response) -> bytes:
    """The response body without its trace id, the only part that varies."""
    return response.content.replace(response.json()["trace_id"].encode(), b"")


def counting(app: FastAPI) -> base.CountingPasswords:
    passwords = base.CountingPasswords(base.PASSWORDS.hasher)
    passwords.verify_dummy("warm-up")
    passwords.calls.clear()
    app.state.passwords = passwords
    return passwords


class HeldPasswords(Passwords):
    """Holds the verify of a stored hash until the test releases it."""

    def __init__(self, hasher: PasswordHasher) -> None:
        super().__init__(hasher)
        self.reached = threading.Event()
        self.release = threading.Event()

    def verify(self, encoded: str, password: str) -> bool:
        if encoded != self._dummy_hash:
            self.reached.set()
            assert self.release.wait(30), "the test never released the verify"
        return super().verify(encoded, password)


def held_login(app: FastAPI, client: TestClient, password: str = base.PASSWORD):
    """Start a login in a thread and return once its verify is held."""
    passwords = HeldPasswords(base.PASSWORDS.hasher)
    app.state.passwords = passwords
    result: list = []
    thread = threading.Thread(
        target=lambda: result.append(base.do_login(client, password=password))
    )
    thread.start()
    assert passwords.reached.wait(30), "the login never reached its verify"
    return passwords, thread, result


def finish(passwords: HeldPasswords, thread: threading.Thread, result: list):
    passwords.release.set()
    thread.join(timeout=30)
    assert not thread.is_alive()
    return result[0]


def test_known_and_unknown_login_answer_alike_through_the_lock(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    locked_at = None
    for attempt in range(1, 9):
        known = base.do_login(client, password="wrong-" + str(attempt))
        unknown = base.do_login(client, login=UNKNOWN, password="wrong")
        base.assert_envelope(known, 401, "unauthenticated")
        base.assert_envelope(unknown, 401, "unauthenticated")
        assert stripped(known) == stripped(unknown), attempt
        if attempt == 5:
            locked_at = clock.now
    assert base.user_state(db_url, user_id) == (5, locked_at + LOCK)

    right = base.do_login(client)
    base.assert_envelope(right, 401, "unauthenticated")
    assert stripped(right) == stripped(base.do_login(client, login=UNKNOWN))
    assert base.user_state(db_url, user_id) == (5, locked_at + LOCK)
    assert base.sessions(db_url) == []

    clock.advance(LOCK)
    assert base.do_login(client).status_code == 200


def test_every_attempt_runs_one_argon2_verify(
    db_url: str, app: FastAPI, client: TestClient, clock: ManualClock
) -> None:
    base.add_user(db_url)
    base.add_user(db_url, "inactive-s12", active=False)
    passwords = counting(app)
    expected: list[str] = []

    def attempt(login: str, password: str, status: int, kind: str) -> None:
        before = len(passwords.calls)
        response = base.do_login(client, login=login, password=password)
        assert response.status_code == status, response.text
        assert passwords.calls[before:] == [kind], (login, password)
        expected.append(kind)

    attempt(UNKNOWN, base.PASSWORD, 401, "dummy")
    attempt("inactive-s12", base.PASSWORD, 401, "dummy")
    for n in range(5):
        attempt(base.USER_LOGIN, f"wrong-{n}", 401, "verify")
    # During the lock neither a wrong nor the right password is checked.
    attempt(base.USER_LOGIN, "wrong-locked", 401, "dummy")
    attempt(base.USER_LOGIN, base.PASSWORD, 401, "dummy")
    clock.advance(LOCK)
    attempt(base.USER_LOGIN, base.PASSWORD, 200, "verify")
    assert passwords.calls == expected


def test_argon2_runs_without_the_user_row_lock(
    db_url: str, app: FastAPI, client: TestClient
) -> None:
    user_id = base.add_user(db_url)
    passwords, thread, result = held_login(app, client)
    try:
        # The attempt is already counted and committed; nothing is held.
        assert base.user_state(db_url, user_id) == (1, None)
        with psycopg.connect(db_url) as conn:
            row = conn.execute(
                "SELECT id FROM app_user WHERE id = %s FOR UPDATE NOWAIT",
                (user_id,),
            ).fetchone()
        assert row == (user_id,)
    finally:
        response = finish(passwords, thread, result)
    assert response.status_code == 200
    assert base.user_state(db_url, user_id) == (0, None)
    assert len(base.sessions(db_url)) == 1


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("password", id="password-changed"),
        pytest.param("inactive", id="deactivated"),
    ],
)
def test_change_during_verify_issues_no_session(
    db_url: str, app: FastAPI, client: TestClient, change: str
) -> None:
    user_id = base.add_user(db_url)
    passwords, thread, result = held_login(app, client)
    try:
        with psycopg.connect(db_url) as conn:
            if change == "password":
                conn.execute(
                    "UPDATE app_user SET password_hash = %s WHERE id = %s",
                    (base.PASSWORDS.hash("s12-new-password-sentinel"), user_id),
                )
            else:
                conn.execute(
                    "UPDATE app_user SET is_active = false WHERE id = %s", (user_id,)
                )
    finally:
        response = finish(passwords, thread, result)
    base.assert_envelope(response, 401, "unauthenticated")
    assert stripped(response) == stripped(base.do_login(client, login=UNKNOWN))
    assert base.sessions(db_url) == []
    assert base.user_state(db_url, user_id) == (1, None)


def test_role_change_during_verify_issues_the_current_role(
    db_url: str, app: FastAPI, client: TestClient
) -> None:
    user_id = base.add_user(db_url, role="author")
    passwords, thread, result = held_login(app, client)
    try:
        with psycopg.connect(db_url) as conn:
            conn.execute(
                "UPDATE app_user SET role = 'viewer' WHERE id = %s", (user_id,)
            )
    finally:
        response = finish(passwords, thread, result)
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "viewer"
    assert base.user_state(db_url, user_id) == (0, None)


def test_fifth_attempt_with_the_right_password_logs_in(
    db_url: str, client: TestClient
) -> None:
    # The fifth attempt is counted, and so locks, before its verify; the
    # right password then lifts the lock with the session it issues.
    user_id = base.add_user(db_url)
    for n in range(4):
        base.do_login(client, password=f"wrong-{n}")
    assert base.user_state(db_url, user_id)[0] == 4
    assert base.do_login(client).status_code == 200
    assert base.user_state(db_url, user_id) == (0, None)
    assert len(base.sessions(db_url)) == 1

"""S2b1: login, lockout, sessions, guard, /auth/me and /auth/csrf.

SEC-S2B-01..03 (docs/specs/auth.md) on PostgreSQL 16 with a manual clock.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import socket
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from argon2 import PasswordHasher, Type, extract_parameters
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pgutil import require_postgres, throwaway_database, upgrade_head
from sqlplus.app import TRACE_HEADER, create_app
from sqlplus.clock import rfc3339
from sqlplus.passwords import Passwords

BASE_URL = "https://testserver"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
CSRF = "/api/v1/auth/csrf"
JSON_TYPE = "application/json; charset=utf-8"
ENVELOPE_FIELDS = {"error_class", "message", "details", "trace_id"}
UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
WIRE_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{43}")
COOKIE_RE = re.compile(
    r"__Host-sqlplus_session=([A-Za-z0-9_-]{43}); HttpOnly; Secure; SameSite=Lax; Path=/"
)
TS_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z")

PASSWORD = "s2b1-sentinel-password-Ωmega"
USER_LOGIN = "Alice.S2b1"
IDLE = timedelta(minutes=30)
ABSOLUTE = timedelta(hours=12)
TICK = timedelta(microseconds=1)


class ManualClock:
    """Starts at the real current time and only moves forward."""

    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        assert delta >= timedelta(0)
        self.now += delta

    def set(self, moment: datetime) -> None:
        assert moment >= self.now
        self.now = moment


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
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


# Cheap Argon2id through the Passwords seam, never through the environment.
PASSWORDS = Passwords(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def app(db_url: str, clock: ManualClock) -> FastAPI:
    application = create_app()
    application.state.clock = clock
    application.state.passwords = PASSWORDS
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as c:
        yield c


def add_user(
    url: str,
    login: str = USER_LOGIN,
    password: str = PASSWORD,
    *,
    active: bool = True,
    role: str = "author",
) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash,"
            " is_active) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (login, "Alice Example", role, PASSWORDS.hash(password), active),
        ).fetchone()
    assert row is not None
    return int(row[0])


def fetch(url: str, sql: str, params: tuple = ()) -> list[tuple]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql, params).fetchall()


def sessions(url: str) -> list[tuple]:
    return fetch(
        url,
        "SELECT id, token_hash, csrf_hash, created_at, last_seen_at, expires_at,"
        " idle_expires_at, revoked_at, ip, user_agent FROM session ORDER BY id",
    )


def user_state(url: str, user_id: int) -> tuple:
    rows = fetch(
        url,
        "SELECT failed_attempts, locked_until FROM app_user WHERE id = %s",
        (user_id,),
    )
    return rows[0]


def do_login(
    client: TestClient,
    login: str = USER_LOGIN,
    password: str = PASSWORD,
    cookie: str | None = None,
):
    client.cookies.clear()
    headers = {} if cookie is None else {"Cookie": f"__Host-sqlplus_session={cookie}"}
    response = client.post(
        LOGIN, json={"login": login, "password": password}, headers=headers
    )
    client.cookies.clear()
    return response


def issued_cookie(response) -> str:
    lines = response.headers.get_list("set-cookie")
    assert len(lines) == 1, lines
    match = COOKIE_RE.fullmatch(lines[0])
    assert match is not None, "cookie line differs from the contract"
    return match[1]


def get(client: TestClient, path: str, cookie: str | None):
    client.cookies.clear()
    headers = {} if cookie is None else {"Cookie": f"__Host-sqlplus_session={cookie}"}
    response = client.get(path, headers=headers)
    client.cookies.clear()
    return response


def assert_envelope(response, status: int, error_class: str) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == JSON_TYPE
    body = response.json()
    assert set(body) == ENVELOPE_FIELDS
    assert body["error_class"] == error_class
    assert re.fullmatch(UUID_RE, body["trace_id"])
    assert body["trace_id"] == response.headers[TRACE_HEADER]
    assert "set-cookie" not in response.headers
    return body


def sha256(wire: str) -> bytes:
    return hashlib.sha256(wire.encode("ascii")).digest()


# --- SEC-S2B-01 / SI-10 ------------------------------------------------------


def test_sec_s2b_01_login_rotates_attacker_fixed_cookie(
    db_url: str, client: TestClient
) -> None:
    user_id = add_user(db_url)
    # The attacker obtains a real session and plants its cookie in the browser.
    fixed = issued_cookie(do_login(client))

    response = do_login(client, cookie=fixed)
    assert response.status_code == 200
    token = issued_cookie(response)
    login_csrf = response.json()["csrf_token"]
    assert token != fixed

    rotated = get(client, CSRF, token)
    assert rotated.status_code == 200
    assert set(rotated.json()) == {"csrf_token"}
    csrf = rotated.json()["csrf_token"]
    assert WIRE_SECRET_RE.fullmatch(csrf)

    me = get(client, ME, token)
    assert me.status_code == 200
    assert me.json() == {
        "user_id": str(user_id),
        "login": USER_LOGIN,
        "display_name": "Alice Example",
        "role": "author",
    }
    body = assert_envelope(get(client, ME, fixed), 401, "unauthenticated")
    assert body["details"] == {"message_key": "auth.unauthenticated"}

    secrets_ = {fixed, token, login_csrf, csrf}
    assert len(secrets_) == 4
    dump = fetch(
        db_url,
        "SELECT coalesce(string_agg(row_to_json(s)::text, ''), '') FROM session s",
    )[0][0]
    dump += fetch(
        db_url, "SELECT string_agg(row_to_json(u)::text, '') FROM app_user u"
    )[0][0]
    for secret in secrets_:
        assert secret not in dump

    rows = sessions(db_url)
    assert len(rows) == 2
    old_row, new_row = rows
    assert old_row[1] == sha256(fixed)
    assert old_row[7] is not None  # fixation: the presented cookie is revoked
    assert new_row[7] is None
    for value in (new_row[1], new_row[2]):
        assert isinstance(value, bytes) and len(value) == 32
    assert new_row[1] == sha256(token)
    assert new_row[2] == sha256(csrf)
    # Decision D3: no client data retained.
    assert new_row[8] is None and new_row[9] is None


def test_unknown_cookie_on_login_is_ignored(db_url: str, client: TestClient) -> None:
    add_user(db_url)
    response = do_login(client, cookie="A" * 43)
    assert response.status_code == 200
    assert len(sessions(db_url)) == 1


def test_csrf_rotation_changes_only_csrf_hash(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    add_user(db_url)
    response = do_login(client)
    token = issued_cookie(response)
    before = sessions(db_url)[0]
    clock.advance(timedelta(minutes=1))
    rotated = get(client, CSRF + "?unknown=1", token)
    assert rotated.status_code == 200
    assert "set-cookie" not in rotated.headers
    after = sessions(db_url)[0]
    assert after[1] == before[1]  # token_hash
    assert after[5] == before[5]  # expires_at
    assert after[2] != before[2]
    assert after[2] == sha256(rotated.json()["csrf_token"])
    assert rotated.json()["csrf_token"] != response.json()["csrf_token"]
    assert get(client, ME + "?x=1&y", token).status_code == 200


# --- SEC-S2B-02 / SI-09 ------------------------------------------------------


def test_sec_s2b_02_argon2id_lockout_and_unlock(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = add_user(db_url)
    row = fetch(db_url, "SELECT row_to_json(u)::text, password_hash FROM app_user u")[0]
    encoded = row[1]
    assert encoded.startswith("$argon2id$")
    assert extract_parameters(encoded).type is Type.ID
    assert PasswordHasher().verify(encoded, PASSWORD)
    assert PASSWORD not in row[0]

    for attempt in range(1, 6):
        body = assert_envelope(
            do_login(client, password="wrong-" + str(attempt)), 401, "unauthenticated"
        )
        assert body["details"] == {"message_key": "auth.unauthenticated"}
        attempts, locked_until = user_state(db_url, user_id)
        assert attempts == attempt
        if attempt < 5:
            assert locked_until is None
        else:
            assert locked_until == clock.now + timedelta(minutes=15)

    locked_at = clock.now
    clock.advance(timedelta(minutes=15) - TICK)
    # S12-AUTH-01: the right password during the lock is the same 401.
    body = assert_envelope(do_login(client), 401, "unauthenticated")
    assert body["details"] == {"message_key": "auth.unauthenticated"}
    assert "locked_until" not in json.dumps(body)
    lock_text = rfc3339(locked_at + timedelta(minutes=15))
    assert lock_text[:16] not in json.dumps(body)
    assert sessions(db_url) == []
    assert user_state(db_url, user_id) == (5, locked_at + timedelta(minutes=15))

    clock.advance(TICK)
    response = do_login(client)
    assert response.status_code == 200
    assert user_state(db_url, user_id) == (0, None)
    assert len(sessions(db_url)) == 1


def test_expired_lock_starts_fresh_window(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = add_user(db_url)
    for _ in range(5):
        do_login(client, password="wrong")
    clock.advance(timedelta(minutes=15))
    assert_envelope(do_login(client, password="wrong"), 401, "unauthenticated")
    assert user_state(db_url, user_id) == (1, None)
    for _ in range(4):
        assert_envelope(do_login(client, password="wrong"), 401, "unauthenticated")
    assert user_state(db_url, user_id) == (5, clock.now + timedelta(minutes=15))
    assert_envelope(do_login(client), 401, "unauthenticated")
    clock.advance(timedelta(minutes=15))
    assert do_login(client).status_code == 200
    assert user_state(db_url, user_id) == (0, None)


class CountingPasswords(Passwords):
    """Records which verify every attempt ran: the stored hash or the dummy."""

    def __init__(self, hasher: PasswordHasher) -> None:
        super().__init__(hasher)
        self.calls: list[str] = []
        self._guard = threading.Lock()

    def verify(self, encoded: str, password: str) -> bool:
        kind = "dummy" if encoded == self._dummy_hash else "verify"
        with self._guard:
            self.calls.append(kind)
        return super().verify(encoded, password)


class SlowClock:
    """Widens the read-count-write window of an attempt (the clock is read
    between the row read and the count update), so a missing row lock shows
    up as a lost count and as more than five verifies of the stored hash."""

    def __init__(self, clock: ManualClock) -> None:
        self.clock = clock

    def __call__(self) -> datetime:
        time.sleep(0.05)
        return self.clock()


def test_sec_s2b_02_parallel_wrong_attempts_serialize(
    db_url: str, app: FastAPI, client: TestClient, clock: ManualClock
) -> None:
    passwords = CountingPasswords(PASSWORDS.hasher)
    # The dummy hash is made lazily; two first calls at once could each make
    # one and blur which hash a verify got.
    passwords.verify_dummy("warm-up")
    passwords.calls.clear()
    app.state.passwords = passwords
    app.state.clock = SlowClock(clock)
    user_id = add_user(db_url)
    barrier = threading.Barrier(10)
    statuses: list[int] = []
    lock = threading.Lock()

    def attempt() -> None:
        barrier.wait()
        response = client.post(LOGIN, json={"login": USER_LOGIN, "password": "bad"})
        with lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    # S12-AUTH-01: the attempts that met the lock answer the same 401.
    assert statuses == [401] * 10
    assert user_state(db_url, user_id)[0] == 5
    assert sorted(passwords.calls) == ["dummy"] * 5 + ["verify"] * 5


def test_unknown_inactive_and_wrong_password_bodies_are_identical(
    db_url: str, client: TestClient
) -> None:
    add_user(db_url)
    add_user(db_url, "inactive-user", active=False)
    bodies = []
    for login, password in (
        ("no-such-login-s2b1", PASSWORD),
        ("inactive-user", PASSWORD),
        (USER_LOGIN, "wrong-password"),
    ):
        response = do_login(client, login=login, password=password)
        assert_envelope(response, 401, "unauthenticated")
        assert login not in response.text
        assert password not in response.text
        bodies.append(
            response.content.replace(response.json()["trace_id"].encode(), b"")
        )
    assert bodies[0] == bodies[1] == bodies[2]


def test_inactive_user_is_401_even_while_locked(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    # Inactive is indistinguishable from unknown, its stored lock included.
    user_id = add_user(db_url, "inactive-locked", active=False)
    locked_until = clock.now + timedelta(minutes=10)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE app_user SET failed_attempts = 5, locked_until = %s WHERE id = %s",
            (locked_until, user_id),
        )
    bodies = []
    for login in ("no-such-login-s2b1", "inactive-locked"):
        response = do_login(client, login=login)
        assert_envelope(response, 401, "unauthenticated")
        bodies.append(
            response.content.replace(response.json()["trace_id"].encode(), b"")
        )
    assert bodies[0] == bodies[1]
    assert user_state(db_url, user_id) == (5, locked_until)
    assert sessions(db_url) == []


# --- SEC-S2B-03 / SI-11 ------------------------------------------------------


def test_sec_s2b_03_idle_boundary(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    add_user(db_url)
    t0 = clock.now
    response = do_login(client)
    token = issued_cookie(response)
    body = response.json()
    assert TS_RE.fullmatch(body["session_expires_at"])
    assert body["session_expires_at"] == rfc3339(t0 + ABSOLUTE)
    assert body["idle_expires_at"] == rfc3339(t0 + IDLE)
    row = sessions(db_url)[0]
    assert row[3] == row[4] == t0
    assert row[5] == t0 + ABSOLUTE
    assert row[6] == t0 + IDLE

    clock.advance(IDLE - TICK)
    assert get(client, ME, token).status_code == 200
    refreshed = sessions(db_url)[0]
    assert refreshed[4] == clock.now
    assert refreshed[6] == clock.now + IDLE
    assert refreshed[5] == t0 + ABSOLUTE

    clock.set(refreshed[6])  # now == idle_expires_at
    assert_envelope(get(client, ME, token), 401, "unauthenticated")
    assert_envelope(get(client, CSRF, token), 401, "unauthenticated")
    assert sessions(db_url)[0] == refreshed  # a rejected request changes no row
    clock.advance(timedelta(hours=1))
    assert_envelope(get(client, ME, token), 401, "unauthenticated")
    assert sessions(db_url)[0] == refreshed


def test_sec_s2b_03_absolute_boundary_with_idle_refresh(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    add_user(db_url)
    t0 = clock.now
    token = issued_cookie(do_login(client))
    expires_at = t0 + ABSOLUTE
    while clock.now + timedelta(minutes=29) < expires_at - TICK:
        clock.advance(timedelta(minutes=29))
        assert get(client, ME, token).status_code == 200
    clock.set(expires_at - TICK)
    assert get(client, ME, token).status_code == 200
    row = sessions(db_url)[0]
    assert row[5] == expires_at  # never extended
    assert row[6] == expires_at  # idle clamped to the absolute limit
    clock.set(expires_at)
    assert_envelope(get(client, ME, token), 401, "unauthenticated")
    assert sessions(db_url)[0] == row


def test_revoked_or_inactive_session_is_401_without_change(
    db_url: str, client: TestClient
) -> None:
    user_id = add_user(db_url)
    token = issued_cookie(do_login(client))
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE app_user SET is_active = false WHERE id = %s", (user_id,))
    before = sessions(db_url)
    assert_envelope(get(client, ME, token), 401, "unauthenticated")
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE app_user SET is_active = true WHERE id = %s", (user_id,))
        conn.execute(
            "UPDATE session SET revoked_at = last_seen_at WHERE token_hash = %s",
            (sha256(token),),
        )
    assert_envelope(get(client, ME, token), 401, "unauthenticated")
    assert sessions(db_url)[0][4:7] == before[0][4:7]


@pytest.mark.parametrize(
    "cookie", [None, "", "A" * 43, "short", "A" * 42 + "=", "A" * 44]
)
def test_me_without_valid_cookie_is_401(
    db_url: str, client: TestClient, cookie: str | None
) -> None:
    # UX-8 step 1: no cookie → 401.
    add_user(db_url)
    assert_envelope(get(client, ME, cookie), 401, "unauthenticated")


# --- Cookie line and strict body --------------------------------------------


def test_cookie_line_exact(db_url: str, client: TestClient) -> None:
    add_user(db_url)
    response = do_login(client)
    assert response.status_code == 200
    token = issued_cookie(response)
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    lowered = response.headers["set-cookie"].lower()
    for forbidden in ("domain", "max-age", "expires"):
        assert forbidden not in lowered
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {
        "user",
        "csrf_token",
        "session_expires_at",
        "idle_expires_at",
    }


def test_false_reject_control_long_password_and_login_case(
    db_url: str, client: TestClient
) -> None:
    password = "p" * 1023 + "Ω"
    assert len(password) == 1024
    add_user(db_url, "Bob.Case", password)
    response = do_login(client, login="bOB.cASE", password=password)
    assert response.status_code == 200
    assert response.json()["user"]["login"] == "Bob.Case"


STRICT_CASES = {
    "syntax": (b'{"login": "a", "password": ', "application/json"),
    "duplicate_key": (
        b'{"login": "a", "password": "x", "password": "y"}',
        "application/json",
    ),
    "unknown_field": (
        b'{"login": "a", "password": "x", "remember": true}',
        "application/json",
    ),
    "missing_field": (b'{"login": "a"}', "application/json"),
    "non_string": (b'{"login": "a", "password": 12345}', "application/json"),
    "null_value": (b'{"login": null, "password": "x"}', "application/json"),
    "nan": (b'{"login": "a", "password": NaN}', "application/json"),
    "infinity": (
        b'{"login": "a", "password": "x", "n": -Infinity}',
        "application/json",
    ),
    "lone_surrogate": (b'{"login": "a", "password": "\\ud800"}', "application/json"),
    "nul": (b'{"login": "a\\u0000", "password": "x"}', "application/json"),
    "over_long_password": (
        json.dumps({"login": "a", "password": "p" * 1025}).encode(),
        "application/json",
    ),
    "empty_login": (b'{"login": "", "password": "x"}', "application/json"),
    "empty_password": (b'{"login": "a", "password": ""}', "application/json"),
    "array": (b'[{"login": "a", "password": "x"}]', "application/json"),
    "empty_body": (b"", "application/json"),
    "utf16": ('{"login": "a", "password": "x"}'.encode("utf-16"), "application/json"),
    "bom": (b'\xef\xbb\xbf{"login": "a", "password": "x"}', "application/json"),
    "bad_utf8": (b'{"login": "\xff", "password": "x"}', "application/json"),
    "text_plain": (b'{"login": "a", "password": "x"}', "text/plain"),
    "no_content_type": (b'{"login": "a", "password": "x"}', None),
    "form": (b"login=a&password=x", "application/x-www-form-urlencoded"),
}


@pytest.mark.parametrize("case", sorted(STRICT_CASES))
def test_strict_body_is_400_never_422(
    db_url: str, client: TestClient, case: str
) -> None:
    add_user(db_url, "a", "x")
    content, content_type = STRICT_CASES[case]
    headers = {} if content_type is None else {"Content-Type": content_type}
    response = client.post(LOGIN, content=content, headers=headers)
    body = assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "request.invalid"}
    assert "password" not in response.text
    assert sessions(db_url) == []
    assert user_state(db_url, 1) == (0, None)


def test_json_with_charset_is_accepted(db_url: str, client: TestClient) -> None:
    add_user(db_url)
    response = client.post(
        LOGIN,
        content=json.dumps({"login": USER_LOGIN, "password": PASSWORD}).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    assert response.status_code == 200


# --- Sentinels and 503 -------------------------------------------------------


def test_sentinels_absent_from_bodies_and_logs(
    db_url: str,
    app: FastAPI,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_user(db_url)
    with TestClient(app, base_url=BASE_URL) as client:
        capsys.readouterr()
        wrong = do_login(client, password="s2b1-wrong-sentinel")
        response = do_login(client)
        token = issued_cookie(response)
        login_csrf = response.json()["csrf_token"]
        rotated = get(client, CSRF, token)
        me = get(client, ME, token)
    csrf = rotated.json()["csrf_token"]
    output = capsys.readouterr()
    logs = output.out + output.err + caplog.text
    records = [json.loads(line) for line in output.out.splitlines() if line]
    assert {r["message_key"] for r in records} >= {"http.access"}
    for sentinel in (PASSWORD, "s2b1-wrong-sentinel", token, login_csrf, csrf):
        assert sentinel not in logs
        for resp in (wrong, me):
            assert sentinel not in resp.text
    assert USER_LOGIN not in logs
    assert "argon2" not in logs
    assert token not in response.text and token not in rotated.text
    assert PASSWORD not in response.text


def _closed_port_url() -> str:
    occupier = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        occupier.bind(("127.0.0.1", 0))
        port = occupier.getsockname()[1]
    finally:
        occupier.close()
    return f"postgresql://s2b1_user:s2b1-dsn-sentinel@127.0.0.1:{port}/s2b1_db"


def test_assist_unavailable_is_503_without_details(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", _closed_port_url())
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    app = create_app()
    app.state.passwords = PASSWORDS
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as client:
        capsys.readouterr()
        login = client.post(LOGIN, json={"login": "a", "password": "x"})
        me = get(client, ME, "A" * 43)
        csrf = get(client, CSRF, "A" * 43)
        no_cookie = get(client, ME, None)
    output = capsys.readouterr()
    for response in (login, me, csrf):
        body = assert_envelope(response, 503, "service_unavailable")
        assert body["details"] == {"message_key": "service.unavailable"}
        for leak in ("s2b1", "127.0.0.1", "postgresql"):
            assert leak not in response.text
    assert_envelope(no_cookie, 401, "unauthenticated")
    for leak in ("s2b1-dsn-sentinel", "s2b1_db", "127.0.0.1"):
        assert leak not in output.out + output.err

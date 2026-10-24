"""S2b3: password reset endpoint, reset-link/admin/revoke CLI.

SEC-S2B-05 (reset part), SEC-S2B-07 (reset and CLI part) and SEC-S2B-08
(docs/specs/auth.md) on PostgreSQL 16 with a manual clock, plus the token
negatives, the shared 400 body and the FALSE-REJECT controls of
docs/API.md «Users».
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
import test_auth_session as base
from conftest import SENTINEL_SECRET_KEY
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sqlplus import cli, reset_tokens
from sqlplus.keys import decode_master_key

RESET = "/api/v1/auth/password/reset"
LOGOUT = "/api/v1/auth/logout"
PASSWORD = "/api/v1/auth/password"
NEW_PASSWORD = "s2b3-new-sentinel-Ωmega15"
RESET_SENTINEL = "s2b3-reset-new-Ωmega15"
ADMIN_LOGIN = "Root.S2b3"
ADMIN_PASSWORD = "s2b3-admin-sentinel-Ωmega"
ORIGIN = "https://testserver"
TS_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z")

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ManualClock = base.ManualClock

MASTER = decode_master_key(SENTINEL_SECRET_KEY)
OTHER_MASTER = hashlib.sha256(MASTER).digest()  # any other 32 bytes


def pca_of(url: str, user_id: int) -> datetime:
    return base.fetch(
        url, "SELECT password_changed_at FROM app_user WHERE id = %s", (user_id,)
    )[0][0]


def hash_of(url: str, user_id: int) -> str:
    return base.fetch(
        url, "SELECT password_hash FROM app_user WHERE id = %s", (user_id,)
    )[0][0]


def epoch_of(url: str, user_id: int) -> int:
    return base.fetch(
        url, "SELECT reset_epoch FROM app_user WHERE id = %s", (user_id,)
    )[0][0]


def user_row(url: str, user_id: int) -> tuple:
    return base.fetch(
        url,
        "SELECT password_hash, password_changed_at, failed_attempts, locked_until"
        " FROM app_user WHERE id = %s",
        (user_id,),
    )[0]


def mint(
    url: str,
    user_id: int,
    now: datetime,
    *,
    lifetime_s: int = 900,
    master: bytes = MASTER,
    pca: datetime | None = None,
) -> str:
    if pca is None:
        pca = pca_of(url, user_id)
    exp_unix = reset_tokens.unix_micros(now) // 1_000_000 + lifetime_s
    return reset_tokens.issue(
        master,
        user_id,
        exp_unix,
        reset_tokens.unix_micros(pca),
        hash_of(url, user_id),
        reset_epoch=epoch_of(url, user_id),
    )


def reset_request(client: TestClient, token: str, new_password: str = NEW_PASSWORD):
    return client.post(RESET, json={"token": token, "new_password": new_password})


def anonymous_body(response) -> bytes:
    """The envelope bytes without trace_id, for the identical-body check."""
    body = base.assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "auth.reset_token_invalid"}
    return response.content.replace(body["trace_id"].encode(), b"")


def run_cli(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdin: str | bytes | None = None,
) -> tuple[int, str, str]:
    """Run the CLI in-process with captured std streams.

    stdin is a byte stream behind a text wrapper, like a real pipe; a str is
    sent as UTF-8.
    """
    if stdin is not None:
        raw = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def cli_admin_create(
    url: str,
    monkeypatch: pytest.MonkeyPatch,
    password: str | bytes,
    *,
    login: str = ADMIN_LOGIN,
    display_name: str = "Root Admin",
) -> tuple[int, str, str]:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
    return run_cli(
        [
            "admin",
            "create",
            "--login",
            login,
            "--display-name",
            display_name,
            "--password-stdin",
        ],
        monkeypatch,
        stdin=password,
    )


# --- SEC-S2B-05, reset part: success consumes links and revokes sessions -----


def test_reset_success_revokes_sessions_and_consumes_every_link(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie_a = base.issued_cookie(base.do_login(client))
    cookie_b = base.issued_cookie(base.do_login(client))
    cookie_c = base.issued_cookie(base.do_login(client))
    clock.advance(timedelta(minutes=1))
    link_early = mint(db_url, user_id, clock.now)
    clock.advance(timedelta(minutes=2))
    link_used = mint(db_url, user_id, clock.now)
    clock.advance(timedelta(minutes=2))
    link_late = mint(db_url, user_id, clock.now)
    with psycopg.connect(db_url) as conn:  # a lockout the reset must clear
        conn.execute(
            "UPDATE app_user SET failed_attempts = 5, locked_until = %s WHERE id = %s",
            (clock.now + timedelta(minutes=10), user_id),
        )
    clock.advance(timedelta(minutes=1))
    t_reset = clock.now

    response = reset_request(client, link_used)
    assert response.status_code == 204, response.text
    assert response.content == b""
    assert "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"

    # Every old cookie is revoked; no session was created.
    for cookie in (cookie_a, cookie_b, cookie_c):
        base.assert_envelope(base.get(client, base.ME, cookie), 401, "unauthenticated")
    rows = base.sessions(db_url)
    assert len(rows) == 3
    assert [row[7] for row in rows] == [t_reset] * 3

    # The used token and every earlier and later link are dead.
    for token in (link_early, link_used, link_late):
        anonymous_body(reset_request(client, token))

    encoded, changed_at, attempts, locked_until = user_row(db_url, user_id)
    assert changed_at == t_reset
    assert attempts == 0 and locked_until is None
    assert base.PASSWORDS.verify(encoded, NEW_PASSWORD)
    assert not base.PASSWORDS.verify(encoded, base.PASSWORD)

    # The new password logs in; the old one does not.
    base.assert_envelope(base.do_login(client), 401, "unauthenticated")
    assert base.do_login(client, password=NEW_PASSWORD).status_code == 200


def test_password_change_invalidates_unused_link(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    login = base.do_login(client)
    cookie = base.issued_cookie(login)
    csrf = login.json()["csrf_token"]
    link = mint(db_url, user_id, clock.now)
    clock.advance(timedelta(minutes=1))

    changed = client.put(
        PASSWORD,
        json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
        headers={"Cookie": f"__Host-sqlplus_session={cookie}", "X-CSRF-Token": csrf},
    )
    assert changed.status_code == 200, changed.text
    anonymous_body(reset_request(client, link))


# --- Decision D13: single use whatever the clock resolution -----------------


def test_links_die_after_reset_at_the_same_clock_reading(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    # The ManualClock is never advanced: both resets write the same
    # password_changed_at, and only the fresh-salted hash tells them apart.
    user_id = base.add_user(db_url)
    link_1 = mint(db_url, user_id, clock.now)
    assert reset_request(client, link_1).status_code == 204
    assert pca_of(db_url, user_id) == clock.now

    link_2 = mint(db_url, user_id, clock.now)
    response = reset_request(client, link_2, new_password=RESET_SENTINEL)
    assert response.status_code == 204, response.text
    assert pca_of(db_url, user_id) == clock.now

    anonymous_body(reset_request(client, link_2))
    anonymous_body(reset_request(client, link_1))
    assert base.do_login(client, password=RESET_SENTINEL).status_code == 200


def test_password_change_at_the_same_clock_reading_kills_link(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE app_user SET password_changed_at = %s WHERE id = %s",
            (clock.now, user_id),
        )
    login = base.do_login(client)
    cookie = base.issued_cookie(login)
    link = mint(db_url, user_id, clock.now)

    changed = client.put(
        PASSWORD,
        json={"current_password": base.PASSWORD, "new_password": NEW_PASSWORD},
        headers={
            "Cookie": f"__Host-sqlplus_session={cookie}",
            "X-CSRF-Token": login.json()["csrf_token"],
        },
    )
    assert changed.status_code == 200, changed.text
    assert pca_of(db_url, user_id) == clock.now
    anonymous_body(reset_request(client, link))


# --- Token negatives: one identical 400 body --------------------------------


def test_reset_token_negatives_share_one_body(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    other_id = base.add_user(db_url, "Bob.S2b3")
    good = mint(db_url, user_id, clock.now)
    user_part, exp_part, mac_part = good.split(".")
    flipped = "B" if mac_part[-1] != "B" else "C"

    negatives = {
        "empty": "",
        "not_a_token": "abc",
        "two_parts": f"{user_part}.{exp_part}",
        "four_parts": good + ".x",
        "non_digit_user": f"x.{exp_part}.{mac_part}",
        "zero_user": f"0.{exp_part}.{mac_part}",
        "leading_zero_user": f"0{user_part}.{exp_part}.{mac_part}",
        "leading_zero_exp": f"{user_part}.0{exp_part}.{mac_part}",
        "huge_user": f"9223372036854775808.{exp_part}.{mac_part}",
        "short_mac": f"{user_part}.{exp_part}." + mac_part[:42],
        "plus_mac": f"{user_part}.{exp_part}." + mac_part[:-1] + "+",
        "overlong_token": good + "A" * 200,
        "bad_mac": f"{user_part}.{exp_part}." + mac_part[:-1] + flipped,
        "other_user_id": f"{other_id}.{exp_part}.{mac_part}",
        "wrong_key": mint(db_url, user_id, clock.now, master=OTHER_MASTER),
        "unknown_user": f"999999999.{exp_part}.{mac_part}",
    }
    clock.advance(timedelta(minutes=1))
    negatives["expired"] = mint(db_url, user_id, clock.now, lifetime_s=60)
    clock.advance(timedelta(seconds=61))

    bodies = []
    for case in sorted(negatives):
        token = negatives[case]
        assert token != good, case
        bodies.append(anonymous_body(reset_request(client, token)))
    assert all(body == bodies[0] for body in bodies), "the 400 bodies differ"

    # An inactive user's valid token gets the same single answer.
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE app_user SET is_active = false WHERE id = %s", (user_id,))
    inactive = mint(db_url, user_id, clock.now)
    assert anonymous_body(reset_request(client, inactive)) == bodies[0]
    assert base.sessions(db_url) == []


def test_reset_token_negatives_change_nothing(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)
    cookie = base.issued_cookie(base.do_login(client))
    clock.advance(timedelta(minutes=1))
    before = user_row(db_url, user_id)

    anonymous_body(reset_request(client, "1.2." + "A" * 43))
    assert user_row(db_url, user_id) == before
    # The session survives a failed reset.
    assert base.get(client, base.ME, cookie).status_code == 200


# --- FALSE-REJECT CONTROL: valid links keep working --------------------------


def test_false_reject_control_fresh_and_boundary_links_reset(
    db_url: str, client: TestClient, clock: ManualClock
) -> None:
    user_id = base.add_user(db_url)

    # A fresh link with the default lifetime.
    fresh = mint(db_url, user_id, clock.now)
    assert reset_request(client, fresh).status_code == 204

    # The 60 s minimum, submitted just before expiry.
    clock.advance(timedelta(minutes=5))
    minimum = mint(db_url, user_id, clock.now, lifetime_s=60)
    exp_unix = reset_tokens.unix_micros(clock.now) // 1_000_000 + 60
    clock.set(
        datetime.fromtimestamp(exp_unix, tz=timezone.utc) - timedelta(microseconds=1)
    )
    assert reset_request(client, minimum).status_code == 204

    # The 86400 s maximum.
    clock.advance(timedelta(minutes=5))
    maximum = mint(db_url, user_id, clock.now, lifetime_s=86400)
    assert reset_request(client, maximum).status_code == 204

    # Boundary passwords: exactly 15, exactly 1024 and non-ASCII characters.
    current = NEW_PASSWORD
    for password in ("a" * 15, "Ω" * 15, "p" * 1023 + "Ω"):
        assert len(password) in (15, 1024)
        clock.advance(timedelta(minutes=1))
        link = mint(db_url, user_id, clock.now)
        response = reset_request(client, link, new_password=password)
        assert response.status_code == 204, (len(password), response.text)
        current = password
    assert base.do_login(client, password=current).status_code == 200


@pytest.mark.parametrize(
    "new_password", ["", "a" * 14, "b" * 1025], ids=["empty", "fourteen", "thousand25"]
)
def test_policy_violation_on_valid_token_keeps_link_usable(
    db_url: str,
    client: TestClient,
    clock: ManualClock,
    new_password: str,
) -> None:
    user_id = base.add_user(db_url)
    cookie = base.issued_cookie(base.do_login(client))
    link = mint(db_url, user_id, clock.now)
    clock.advance(timedelta(minutes=1))
    before = user_row(db_url, user_id)

    body = base.assert_envelope(
        reset_request(client, link, new_password=new_password), 400, "invalid_request"
    )
    assert body["details"] == {"message_key": "auth.password_policy"}
    assert user_row(db_url, user_id) == before
    assert base.get(client, base.ME, cookie).status_code == 200

    # The same link still works with a compliant password.
    clock.advance(timedelta(minutes=1))
    assert reset_request(client, link).status_code == 204


RESET_STRICT_BODIES = {
    "missing_field": {"token": "1.2." + "A" * 43},
    "unknown_field": {
        "token": "1.2." + "A" * 43,
        "new_password": NEW_PASSWORD,
        "remember": True,
    },
    "non_string_token": {"token": 42, "new_password": NEW_PASSWORD},
    "null_password": {"token": "1.2." + "A" * 43, "new_password": None},
    "array": ["1.2." + "A" * 43, NEW_PASSWORD],
}


@pytest.mark.parametrize("case", sorted(RESET_STRICT_BODIES))
def test_reset_strict_body_is_400_never_422(
    db_url: str, client: TestClient, case: str
) -> None:
    base.add_user(db_url)
    response = client.post(RESET, json=RESET_STRICT_BODIES[case])
    body = base.assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "request.invalid"}
    assert NEW_PASSWORD not in response.text


def test_reset_wrong_media_type_is_400(db_url: str, client: TestClient) -> None:
    base.add_user(db_url)
    response = client.post(
        RESET,
        content=b'{"token": "x", "new_password": "y"}',
        headers={"Content-Type": "text/plain"},
    )
    base.assert_envelope(response, 400, "invalid_request")


# --- CLI: sqlplus admin reset-link -------------------------------------------


def test_cli_reset_link_prints_only_url_and_expiry(
    db_url: str,
    client: TestClient,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = base.add_user(db_url)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", ORIGIN)

    code, out, err = run_cli(
        ["admin", "reset-link", "--login", base.USER_LOGIN], monkeypatch
    )
    assert code == 0, err
    assert err == ""
    lines = out.splitlines()
    assert len(lines) == 2, out

    reset_url, expires_at = lines
    prefix = f"{ORIGIN}/login#reset_token="
    assert reset_url.startswith(prefix)
    token = reset_url[len(prefix) :]
    parsed = reset_tokens.parse(token)
    assert parsed is not None and parsed.user_id == user_id
    assert TS_RE.fullmatch(expires_at)
    expires_datetime = datetime.fromtimestamp(parsed.exp_unix, tz=timezone.utc)
    assert expires_at == (
        f"{expires_datetime.strftime('%Y-%m-%dT%H:%M:%S')}."
        f"{expires_datetime.microsecond:06d}Z"
    )
    assert reset_tokens.verify(
        MASTER,
        parsed,
        clock.now,
        pca_of(db_url, user_id),
        hash_of(db_url, user_id),
        reset_epoch=epoch_of(db_url, user_id),
    )

    # The printed link resets the password over HTTP.
    assert reset_request(client, token).status_code == 204
    assert base.do_login(client, password=NEW_PASSWORD).status_code == 200


def test_cli_reset_link_lifetime_bounds(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    base.add_user(db_url)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", ORIGIN)

    for lifetime in (59, 0, -1, 86401):
        code, out, err = run_cli(
            [
                "admin",
                "reset-link",
                "--login",
                base.USER_LOGIN,
                "--expires-in-seconds",
                str(lifetime),
            ],
            monkeypatch,
        )
        assert code == 1, lifetime
        assert out == ""
        assert err.count("\n") == 1
        assert SENTINEL_SECRET_KEY not in err
        assert db_url not in err

    for lifetime in (60, 900, 86400):
        code, out, err = run_cli(
            [
                "admin",
                "reset-link",
                "--login",
                base.USER_LOGIN,
                "--expires-in-seconds",
                str(lifetime),
            ],
            monkeypatch,
        )
        assert code == 0, err
        parsed = reset_tokens.parse(out.splitlines()[0].rsplit("reset_token=", 1)[1])
        assert parsed is not None
        now_unix = reset_tokens.unix_micros(datetime.now(timezone.utc)) // 1_000_000
        assert now_unix + lifetime - 5 <= parsed.exp_unix <= now_unix + lifetime + 5


def test_cli_reset_link_requires_a_valid_origin(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    base.add_user(db_url)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)

    monkeypatch.delenv("SQLPLUS_PUBLIC_ORIGIN", raising=False)
    code, out, err = run_cli(
        ["admin", "reset-link", "--login", base.USER_LOGIN], monkeypatch
    )
    assert code == 1
    assert out == ""
    assert "SQLPLUS_PUBLIC_ORIGIN" in err
    assert err.count("\n") == 1

    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", "https://example.com/login")
    code, out, err = run_cli(
        ["admin", "reset-link", "--login", base.USER_LOGIN], monkeypatch
    )
    assert code == 1
    assert out == ""
    assert "SQLPLUS_PUBLIC_ORIGIN" in err
    assert "https://example.com/login" not in err


def test_cli_reset_link_unknown_login(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    base.add_user(db_url)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", ORIGIN)
    code, out, err = run_cli(
        ["admin", "reset-link", "--login", "no-such-login"], monkeypatch
    )
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1


# --- CLI: sqlplus admin create and sessions revoke-all (SEC-S2B-08) ---------


def test_sec_s2b_08_no_http_bootstrap_admin(db_url: str, client: TestClient) -> None:
    for path in ("/api/v1/bootstrap", "/api/v1/setup", "/api/v1/auth/register"):
        base.assert_envelope(client.post(path, json={}), 404, "not_found")


def test_cli_admin_create_then_login_and_duplicate_refused(
    db_url: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capsys.readouterr()

    code, out, err = cli_admin_create(db_url, monkeypatch, ADMIN_PASSWORD)
    assert code == 0, err
    assert out == ""
    assert err == ""

    row = base.fetch(
        db_url,
        "SELECT login, display_name, role, password_hash, is_active FROM app_user",
    )[0]
    assert row[:3] == (ADMIN_LOGIN, "Root Admin", "admin")
    assert row[4] is True
    assert row[3].startswith("$argon2id$")
    assert ADMIN_PASSWORD not in row[3]

    # No secrets in the CLI output or in anything the process printed.
    printed = out + err + capsys.readouterr().out
    for secret in (ADMIN_PASSWORD, db_url, SENTINEL_SECRET_KEY):
        assert secret not in printed

    # The created admin logs in over HTTP.
    login = base.do_login(client, login=ADMIN_LOGIN.lower(), password=ADMIN_PASSWORD)
    assert login.status_code == 200, login.text

    # A case-insensitive duplicate is refused and creates nothing.
    code, out, err = cli_admin_create(db_url, monkeypatch, ADMIN_PASSWORD)
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert ADMIN_PASSWORD not in err
    assert len(base.fetch(db_url, "SELECT id FROM app_user")) == 1


def test_cli_admin_create_policy_and_prompts(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)

    # The shared policy applies to the CLI too.
    code, out, err = cli_admin_create(db_url, monkeypatch, "short")
    assert code == 1
    assert out == ""
    assert "15..1024" in err
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 0

    # A trailing newline from `echo` is not part of the password.
    code, out, err = cli_admin_create(db_url, monkeypatch, ADMIN_PASSWORD + "\n")
    assert code == 0, err
    assert base.PASSWORDS.verify(
        base.fetch(db_url, "SELECT password_hash FROM app_user")[0][0],
        ADMIN_PASSWORD,
    )

    # Interactive double entry: a mismatch refuses and creates nothing.
    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM app_user")
    answers = iter((ADMIN_PASSWORD, "different-" + ADMIN_PASSWORD))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    code, out, err = run_cli(
        ["admin", "create", "--login", ADMIN_LOGIN, "--display-name", "Root Admin"],
        monkeypatch,
    )
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 0

    matching = iter((ADMIN_PASSWORD, ADMIN_PASSWORD))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(matching))
    code, out, err = run_cli(
        ["admin", "create", "--login", ADMIN_LOGIN, "--display-name", "Root Admin"],
        monkeypatch,
    )
    assert code == 0, err
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 1


def test_cli_admin_create_stdin_is_strict_utf8_bytes(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stored_hash() -> str:
        return base.fetch(db_url, "SELECT password_hash FROM app_user")[0][0]

    def reset_table() -> None:
        with psycopg.connect(db_url) as conn:
            conn.execute("DELETE FROM app_user")

    # Invalid UTF-8 (a cp1251 spelling) is refused, nothing is created.
    code, out, err = cli_admin_create(
        db_url, monkeypatch, "пароль-длиной-15+".encode("cp1251")
    )
    assert code == 1
    assert out == ""
    assert "not valid UTF-8" in err
    assert err.count("\n") == 1
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 0

    # Exactly one trailing \r\n or \n is dropped; a lone \r and a second
    # terminator are part of the password.
    for sent, stored in (
        (ADMIN_PASSWORD + "\r\n", ADMIN_PASSWORD),
        (ADMIN_PASSWORD + "\n", ADMIN_PASSWORD),
        (ADMIN_PASSWORD + "\r", ADMIN_PASSWORD + "\r"),
        (ADMIN_PASSWORD + "\n\n", ADMIN_PASSWORD + "\n"),
        (ADMIN_PASSWORD + "\r\n\r\n", ADMIN_PASSWORD + "\r\n"),
    ):
        code, out, err = cli_admin_create(db_url, monkeypatch, sent.encode("utf-8"))
        assert code == 0, err
        assert base.PASSWORDS.verify(stored_hash(), stored), repr(sent)
        reset_table()

    # FALSE-REJECT CONTROL: 1024 four-byte characters plus \r\n is exactly
    # the bound and is accepted.
    widest = "\U0001f600" * 1024
    data = (widest + "\r\n").encode("utf-8")
    assert len(data) == cli.MAX_PASSWORD_STDIN_BYTES == 4 * 1024 + 2
    code, out, err = cli_admin_create(db_url, monkeypatch, data)
    assert code == 0, err
    assert base.PASSWORDS.verify(stored_hash(), widest)
    reset_table()

    # One byte more is the policy error, without reading the rest.
    stream = io.BytesIO(b"a" * 10_000)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(stream))
    code, out, err = run_cli(
        [
            "admin",
            "create",
            "--login",
            ADMIN_LOGIN,
            "--display-name",
            "Root Admin",
            "--password-stdin",
        ],
        monkeypatch,
    )
    assert code == 1
    assert "15..1024" in err
    assert stream.tell() == cli.MAX_PASSWORD_STDIN_BYTES + 1
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 0


@pytest.mark.parametrize(
    ("login", "display_name"),
    [
        ("", "Root Admin"),
        (" root", "Root Admin"),
        ("root ", "Root Admin"),
        ("r" * 129, "Root Admin"),
        ("root", ""),
        ("root", "   "),
        ("root", " Root Admin"),
        ("root", "Root Admin "),
        ("root", "n" * 257),
    ],
    ids=[
        "empty_login",
        "leading_space_login",
        "trailing_space_login",
        "long_login",
        "empty_name",
        "blank_name",
        "leading_space_name",
        "trailing_space_name",
        "long_name",
    ],
)
def test_cli_admin_create_name_checks_match_ddl(
    db_url: str, monkeypatch: pytest.MonkeyPatch, login: str, display_name: str
) -> None:
    code, out, err = cli_admin_create(
        db_url, monkeypatch, ADMIN_PASSWORD, login=login, display_name=display_name
    )
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert "without surrounding whitespace" in err
    assert "failed" not in err
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 0


def test_cli_admin_create_name_bounds_accepted(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FALSE-REJECT CONTROL: the widest names the DDL allows.
    code, out, err = cli_admin_create(
        db_url,
        monkeypatch,
        ADMIN_PASSWORD,
        login="L" * 128,
        display_name="Имя " + "n" * 252,
    )
    assert code == 0, err
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 1


def test_cli_admin_create_unique_race_is_login_exists(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A concurrent create holds an uncommitted row: the CLI's pre-check
    # does not see it, and its insert then hits app_user_login_ci_uq.
    result: list[tuple[int, str, str]] = []
    with psycopg.connect(db_url) as rival:
        rival.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash)"
            " VALUES (%s, 'Rival', 'admin', %s)",
            (ADMIN_LOGIN.upper(), base.PASSWORDS.hash(ADMIN_PASSWORD)),
        )
        worker = threading.Thread(
            target=lambda: result.append(
                cli_admin_create(db_url, monkeypatch, ADMIN_PASSWORD)
            )
        )
        worker.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            waiting = base.fetch(
                db_url,
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE wait_event_type = 'Lock'"
                " AND left(query, 20) = 'INSERT INTO app_user'",
            )[0][0]
            if waiting:
                break
            time.sleep(0.05)
        assert waiting, "the CLI insert never waited on the rival row"
        rival.commit()
        worker.join(timeout=30)
    assert not worker.is_alive()
    code, out, err = result[0]
    assert code == 1
    assert out == ""
    assert err == "sqlplus: admin create: the login already exists\n"
    assert base.fetch(db_url, "SELECT display_name FROM app_user") == [("Rival",)]


def test_sec_s2b_08_cli_revoke_all(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    base.add_user(db_url)
    cookie_a = base.issued_cookie(base.do_login(client))
    cookie_b = base.issued_cookie(base.do_login(client))
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)

    code, out, err = run_cli(["sessions", "revoke-all"], monkeypatch)
    assert code == 0, err
    assert out == "2\n"
    assert err == ""

    for cookie in (cookie_a, cookie_b):
        base.assert_envelope(base.get(client, base.ME, cookie), 401, "unauthenticated")
    assert all(row[7] is not None for row in base.sessions(db_url))

    # A second run on nothing active still succeeds.
    code, out, err = run_cli(["sessions", "revoke-all"], monkeypatch)
    assert code == 0, err
    assert out == "0\n"


def test_cli_revoke_all_tolerates_clock_skew_and_expired_rows(
    db_url: str, client: TestClient, clock: ManualClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The API host's clock runs an hour ahead of the CLI host's.
    user_id = base.add_user(db_url)
    clock.advance(timedelta(hours=1))
    ahead = base.issued_cookie(base.do_login(client))
    # An expired, never-revoked row is revoked too.
    past = datetime.now(timezone.utc) - timedelta(days=2)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO session (user_id, token_hash, csrf_hash, created_at,"
            " last_seen_at, expires_at, idle_expires_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                user_id,
                hashlib.sha256(b"expired-token").digest(),
                hashlib.sha256(b"expired-csrf").digest(),
                past,
                past,
                past + timedelta(hours=12),
                past + timedelta(minutes=30),
            ),
        )
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    before = datetime.now(timezone.utc)

    code, out, err = run_cli(["sessions", "revoke-all"], monkeypatch)
    assert code == 0, err
    assert out == "2\n"
    assert err == ""
    rows = {row[3]: row[7] for row in base.sessions(db_url)}
    # The skewed row keeps revoked_at >= created_at.
    assert rows[clock.now] == clock.now
    assert before <= rows[past] <= datetime.now(timezone.utc)
    base.assert_envelope(base.get(client, base.ME, ahead), 401, "unauthenticated")


@pytest.mark.parametrize(
    ("argv", "label"),
    [
        (
            [
                "admin",
                "create",
                "--login",
                ADMIN_LOGIN,
                "--display-name",
                "Root Admin",
                "--password-stdin",
            ],
            "admin create",
        ),
        (["admin", "reset-link", "--login", ADMIN_LOGIN], "admin reset-link"),
        (["sessions", "revoke-all"], "sessions revoke-all"),
    ],
    ids=["create", "reset_link", "revoke_all"],
)
def test_cli_without_database_fails_safely(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], label: str
) -> None:
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli(argv, monkeypatch, stdin=ADMIN_PASSWORD)
    assert code == 1
    assert out == ""
    assert err == f"sqlplus: {label}: the assist database is unavailable\n"
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1", ":9"):
        assert secret not in err


# --- SEC-S2B-07: sentinels through the reset flow and the CLI ----------------


def test_reset_sentinels_absent_from_bodies_logs_and_cli_output(
    db_url: str,
    app: FastAPI,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    base.add_user(db_url)
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", ORIGIN)
    capsys.readouterr()

    with TestClient(
        app, base_url=base.BASE_URL, raise_server_exceptions=False
    ) as scoped:
        login = base.do_login(client=scoped)
        assert login.status_code == 200, login.text
        # issued_cookie asserts the exact Set-Cookie line (SI-13).
        cookie = base.issued_cookie(login)
        login_csrf = login.json()["csrf_token"]

        rotated = base.get(scoped, base.CSRF, cookie)
        assert rotated.status_code == 200
        csrf = rotated.json()["csrf_token"]

        code, out, err = run_cli(
            ["admin", "reset-link", "--login", base.USER_LOGIN], monkeypatch
        )
        assert code == 0, err
        assert err == ""
        token = out.splitlines()[0].rsplit("reset_token=", 1)[1]

        reset = reset_request(scoped, token, new_password=RESET_SENTINEL)
        assert reset.status_code == 204, reset.text
        replay = reset_request(scoped, token, new_password=RESET_SENTINEL)
        anonymous_body(replay)

        relogin = base.do_login(client=scoped, password=RESET_SENTINEL)
        assert relogin.status_code == 200, relogin.text
        cookie2 = base.issued_cookie(relogin)
        csrf2 = relogin.json()["csrf_token"]
        changed = scoped.put(
            PASSWORD,
            json={
                "current_password": RESET_SENTINEL,
                "new_password": NEW_PASSWORD,
            },
            headers={
                "Cookie": f"__Host-sqlplus_session={cookie2}",
                "X-CSRF-Token": csrf2,
            },
        )
        assert changed.status_code == 200, changed.text
        cookie3 = base.issued_cookie(changed)
        csrf3 = changed.json()["csrf_token"]
        logged_out = scoped.post(
            LOGOUT,
            headers={
                "Cookie": f"__Host-sqlplus_session={cookie3}",
                "X-CSRF-Token": csrf3,
            },
        )
        assert logged_out.status_code == 204
        assert logged_out.content == b""
        revoked = base.get(scoped, base.ME, cookie3)

    output = capsys.readouterr()
    logs = output.out + output.err + caplog.text
    records = [json.loads(line) for line in output.out.splitlines() if line]
    assert {record["message_key"] for record in records} >= {"http.access"}

    responses = (login, rotated, reset, replay, relogin, changed, logged_out, revoked)
    # Password sentinels never leave any response or log.
    for sentinel in (base.PASSWORD, RESET_SENTINEL, NEW_PASSWORD):
        assert sentinel not in logs
        for response in responses:
            assert sentinel not in response.text
    # Cookie/CSRF/reset-token sentinels never leave a log; the CLI stdout is
    # the one allowed place of the token (out, not logs).
    for sentinel in (cookie, login_csrf, csrf, cookie2, csrf2, cookie3, csrf3, token):
        assert sentinel not in logs
    # Cookie sentinels are absent from every body.
    for sentinel in (cookie, cookie2, cookie3):
        for response in responses:
            assert sentinel not in response.text
    # A CSRF sentinel appears only in the body that issued it.
    for sentinel, issuing in (
        (login_csrf, login),
        (csrf, rotated),
        (csrf3, changed),
    ):
        for response in responses:
            if response is not issuing:
                assert sentinel not in response.text
    assert err == ""

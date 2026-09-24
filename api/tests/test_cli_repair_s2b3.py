"""S2b3 repair 1: argument errors, the HTTP text rule and driver errors in the CLI.

- F-S2b3-1: an argparse error is one stderr line without any argv value.
- F-S2b3-2: password, login and display name follow the HTTP strict JSON text
  rule (no U+0000, encodable as UTF-8), so a CLI-created admin can log in.
- F-S2b3-3: an origin with an empty query or fragment separator is refused.
- Only a failed connect is "the assist database is unavailable"; any other
  driver error is the generic one-line failure.
"""

from __future__ import annotations

import contextlib

import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
import test_auth_session as base
from conftest import SENTINEL_SECRET_KEY
from fastapi.testclient import TestClient

from sqlplus import cli
from sqlplus.config import SettingsError, normalize_public_origin
from sqlplus.strict_json import is_contract_text, parse_strict_json

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

run_cli = s2b3.run_cli
cli_admin_create = s2b3.cli_admin_create
ADMIN_LOGIN = s2b3.ADMIN_LOGIN
ADMIN_PASSWORD = s2b3.ADMIN_PASSWORD
SENTINEL = "PASSWORD_SENTINEL_123"


def users(url: str) -> int:
    return base.fetch(url, "SELECT count(*) FROM app_user")[0][0]


# --- F-S2b3-1: argument errors ------------------------------------------------

ARG_ERRORS = {
    "top_unknown_option": ["--bogus", SENTINEL],
    "top_unknown_subcommand": [SENTINEL],
    "top_missing_subcommand": [],
    "top_extra_argument": ["sessions", "revoke-all", SENTINEL],
    "serve_invalid_int": ["serve", "--port", SENTINEL],
    "serve_unknown_option": ["serve", "--bogus", SENTINEL],
    "admin_unknown_subcommand": ["admin", SENTINEL],
    "admin_missing_subcommand": ["admin"],
    "create_password_in_argv": [
        "admin",
        "create",
        "--login",
        "root",
        "--display-name",
        "Root",
        "--password",
        SENTINEL,
    ],
    "create_password_equals": [
        "admin",
        "create",
        "--login",
        "root",
        "--display-name",
        "Root",
        f"--password={SENTINEL}",
    ],
    "create_missing_required": ["admin", "create", "--login", SENTINEL],
    "create_missing_value": ["admin", "create", "--display-name", SENTINEL, "--login"],
    "reset_link_invalid_int": [
        "admin",
        "reset-link",
        "--login",
        "admin",
        "--expires-in-seconds",
        SENTINEL,
    ],
    "reset_link_unknown_option": [
        "admin",
        "reset-link",
        "--login",
        "admin",
        "--bogus",
        SENTINEL,
    ],
    "reset_link_missing_required": [
        "admin",
        "reset-link",
        "--expires-in-seconds",
        "900",
    ],
    "sessions_unknown_subcommand": ["sessions", SENTINEL],
    "sessions_missing_subcommand": ["sessions"],
    "revoke_all_unknown_option": ["sessions", "revoke-all", f"--{SENTINEL}"],
}


@pytest.mark.parametrize("case", sorted(ARG_ERRORS))
def test_argument_errors_are_one_line_without_values(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    code, out, err = run_cli(ARG_ERRORS[case], monkeypatch)
    assert code == 2
    assert out == ""
    assert err.count("\n") == 1
    assert err.endswith("\n")
    assert err.startswith("sqlplus")
    assert "--help" in err
    assert SENTINEL not in out + err


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["admin", "--help"],
        ["admin", "create", "--help"],
        ["admin", "reset-link", "--help"],
        ["sessions", "revoke-all", "--help"],
    ],
    ids=["top", "admin", "create", "reset_link", "revoke_all"],
)
def test_help_keeps_its_normal_output(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    code, out, err = run_cli(argv, monkeypatch)
    assert code == 0
    assert out.startswith("usage: sqlplus")
    assert err == ""


# --- F-S2b3-2 and note 1: the HTTP text rule ------------------------------------


def test_contract_text_rule_is_the_parser_rule() -> None:
    assert is_contract_text("пароль-\U0001f600")
    assert is_contract_text("")
    assert not is_contract_text("a\x00b")
    assert not is_contract_text("a\ud800b")
    # The same function decides for the HTTP parser.
    with pytest.raises(ValueError):
        parse_strict_json(b'{"password": "a\\u0000b"}')
    with pytest.raises(ValueError):
        parse_strict_json(b'{"password": "a\\ud800b"}')
    assert parse_strict_json('{"p": "пароль-\U0001f600"}'.encode()) == {
        "p": "пароль-\U0001f600"
    }


def create_argv(login: str = ADMIN_LOGIN, display_name: str = "Root Admin"):
    return ["admin", "create", "--login", login, "--display-name", display_name]


def assert_refused(
    db_url: str, code: int, out: str, err: str, forbidden: tuple[str, ...]
) -> None:
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert "failed" not in err
    for value in forbidden:
        assert value not in err
    assert users(db_url) == 0


@pytest.mark.parametrize(
    "password",
    ["valid-admin-\x00password", "valid-admin-password\x00"],
    ids=["inner_nul", "trailing_nul"],
)
def test_stdin_password_with_nul_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    code, out, err = cli_admin_create(db_url, monkeypatch, password)
    assert_refused(db_url, code, out, err, (password, "valid-admin"))
    assert "password" in err


def test_stdin_password_with_lone_surrogate_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An encoded lone surrogate (CESU-8 style) is not valid UTF-8.
    data = b"valid-admin-password-" + b"\xed\xa0\x80"
    code, out, err = cli_admin_create(db_url, monkeypatch, data)
    assert_refused(db_url, code, out, err, ("valid-admin",))
    assert "password" in err


@pytest.mark.parametrize(
    "password",
    ["valid-admin-\x00password", "valid-admin-\ud800password"],
    ids=["nul", "lone_surrogate"],
)
def test_prompt_password_outside_text_rule_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    # On Windows a function key can yield "\x00" from getpass.
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", db_url)
    answers = iter((password, password))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    code, out, err = run_cli(create_argv(), monkeypatch)
    assert_refused(db_url, code, out, err, ("valid-admin",))
    assert "password" in err


@pytest.mark.parametrize(
    ("login", "display_name", "argument"),
    [
        ("root\x00" + SENTINEL, "Root Admin", "--login"),
        ("root\udcff" + SENTINEL, "Root Admin", "--login"),
        ("root", "Root\x00" + SENTINEL, "--display-name"),
        ("root", "Root\udcff" + SENTINEL, "--display-name"),
    ],
    ids=["login_nul", "login_surrogate", "name_nul", "name_surrogate"],
)
def test_names_outside_text_rule_are_refused(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    login: str,
    display_name: str,
    argument: str,
) -> None:
    code, out, err = cli_admin_create(
        db_url, monkeypatch, ADMIN_PASSWORD, login=login, display_name=display_name
    )
    assert_refused(db_url, code, out, err, (SENTINEL,))
    assert argument in err


@pytest.mark.parametrize(
    "login",
    ["root\x00" + SENTINEL, "root\udcff" + SENTINEL],
    ids=["nul", "surrogate"],
)
def test_reset_link_login_outside_text_rule_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, login: str
) -> None:
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", s2b3.ORIGIN)
    code, out, err = run_cli(["admin", "reset-link", "--login", login], monkeypatch)
    assert code == 1
    assert out == ""
    assert err.count("\n") == 1
    assert "--login" in err
    assert SENTINEL not in err


def test_false_reject_control_non_ascii_password_logs_in(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Cyrillic plus an emoji, through stdin and through the prompt.
    password = "пароль-админа-\U0001f510-Ω"
    code, out, err = cli_admin_create(db_url, monkeypatch, password + "\n")
    assert code == 0, err
    assert out == err == ""
    response = base.do_login(client, login=ADMIN_LOGIN, password=password)
    assert response.status_code == 200, response.text

    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM session")
        conn.execute("DELETE FROM app_user")
    answers = iter((password, password))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    code, out, err = run_cli(
        create_argv(login="Кириллица.Админ", display_name="Админ \U0001f510"),
        monkeypatch,
    )
    assert code == 0, err
    response = base.do_login(client, login="кириллица.админ", password=password)
    assert response.status_code == 200, response.text


# --- F-S2b3-3: empty query and fragment separators ------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "https://testserver?",
        "https://testserver#",
        "https://testserver/?",
        "https://testserver/#",
        "https://testserver/?#",
        "https://testserver?#",
        "https://testserver:8443?",
        "https://[::1]#",
    ],
)
def test_origin_with_empty_query_or_fragment_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    with pytest.raises(SettingsError, match="SQLPLUS_PUBLIC_ORIGIN"):
        normalize_public_origin(value)
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert value not in err


@pytest.mark.parametrize(
    ("value", "origin"),
    [
        ("https://testserver", "https://testserver"),
        ("https://testserver/", "https://testserver"),
        ("https://testserver:8443", "https://testserver:8443"),
        ("http://[::1]:8080/", "http://[::1]:8080"),
    ],
)
def test_false_reject_control_origin_without_separators(
    value: str, origin: str
) -> None:
    assert normalize_public_origin(value) == origin


# --- Note 2: only a failed connect is "database unavailable" -------------------


class _DeadlockConnection:
    """An open connection whose first statement fails like a deadlock."""

    def __enter__(self) -> _DeadlockConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, *args: object, **kwargs: object):
        raise psycopg.errors.DeadlockDetected(
            "deadlock detected host=cli-host-sentinel user=cli-user-sentinel"
        )


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["sessions", "revoke-all"], "sessions revoke-all"),
        (["admin", "reset-link", "--login", ADMIN_LOGIN], "admin reset-link"),
        (create_argv() + ["--password-stdin"], "admin create"),
    ],
    ids=["revoke_all", "reset_link", "create"],
)
def test_driver_error_after_connect_is_generic_line(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], command: str
) -> None:
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", s2b3.ORIGIN)
    monkeypatch.setattr(
        cli.psycopg, "connect", lambda *args, **kwargs: _DeadlockConnection()
    )
    assert issubclass(psycopg.errors.DeadlockDetected, psycopg.OperationalError)
    code, out, err = run_cli(argv, monkeypatch, stdin=ADMIN_PASSWORD)
    assert code == 1
    assert out == ""
    assert err == f"sqlplus: {command} failed\n"
    for secret in ("cli-host-sentinel", "cli-user-sentinel", "deadlock"):
        assert secret not in err
    assert SENTINEL_SECRET_KEY not in err


def test_unreachable_server_is_the_unavailable_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli(["sessions", "revoke-all"], monkeypatch)
    assert code == 1
    assert out == ""
    assert err == "sqlplus: sessions revoke-all: the assist database is unavailable\n"
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1"):
        assert secret not in err

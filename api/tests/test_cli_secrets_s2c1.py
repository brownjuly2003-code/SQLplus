"""S2c1: `secrets rotate` argument rules and two S2b3 CLI fixes, no PostgreSQL.

- Every argument violation exits non-zero before the database is touched
  (the connect seam records calls and must stay unused).
- The generic driver failure names the full command path.
- Ctrl+C at the password prompt or mid-command is one line, exit 130.
"""

from __future__ import annotations

import contextlib

import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
from conftest import SENTINEL_SECRET_KEY

from sqlplus import cli

run_cli = s2b3.run_cli
NEW_ENV = "S2C1_NEW_KEY_ENV_SENTINEL"
NEW_KEY = "s2c1-new-key-sentinel" + "A" * 22
assert len(NEW_KEY) == 43


def rotate_argv(version: str = "2", env: str = NEW_ENV) -> list[str]:
    return ["secrets", "rotate", "--new-key-version", version, "--new-key-env", env]


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    calls: list[object] = []

    def record(*args: object, **kwargs: object) -> None:
        calls.append(args)
        raise AssertionError("the database must not be touched")

    monkeypatch.setattr(cli.psycopg, "connect", record)
    monkeypatch.setenv(NEW_ENV, NEW_KEY)
    return calls


def assert_one_line_without_secrets(out: str, err: str, *extra: str) -> None:
    assert out == ""
    assert err.startswith("sqlplus: secrets rotate: ")
    assert err.endswith("\n") and err.count("\n") == 1
    for secret in (SENTINEL_SECRET_KEY, NEW_KEY, NEW_ENV, *extra):
        assert secret not in err


@pytest.mark.parametrize(
    "version",
    ["+2", " 2", "02", "2_0", "0", "-1", "2.0", "abc", "2147483648", "２", ""],
)
def test_non_canonical_new_version_is_refused_before_connect(
    monkeypatch: pytest.MonkeyPatch, connects: list[object], version: str
) -> None:
    code, out, err = run_cli(rotate_argv(version), monkeypatch)
    assert code == 1
    assert err.startswith("sqlplus: secrets rotate: --new-key-version must be")
    assert_one_line_without_secrets(out, err)
    assert connects == []


@pytest.mark.parametrize(
    "env",
    ["lower_case", "1ABC", "A-B", "A B", "", "A" * 129, "Ä"],
    ids=["lower", "digit_first", "dash", "space", "empty", "too_long", "non_ascii"],
)
def test_malformed_env_name_is_refused_before_connect(
    monkeypatch: pytest.MonkeyPatch, connects: list[object], env: str
) -> None:
    code, out, err = run_cli(rotate_argv(env=env), monkeypatch)
    assert code == 1
    assert "--new-key-env must name an environment variable" in err
    assert_one_line_without_secrets(out, err, *([env] if len(env) > 2 else []))
    assert connects == []


@pytest.mark.parametrize(
    "value",
    [None, "", "short", NEW_KEY + "=", NEW_KEY[:-1] + "B", SENTINEL_SECRET_KEY],
    ids=["unset", "empty", "short", "padded", "non_canonical", "same_as_current"],
)
def test_bad_new_key_is_refused_before_connect(
    monkeypatch: pytest.MonkeyPatch, connects: list[object], value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(NEW_ENV)
    else:
        monkeypatch.setenv(NEW_ENV, value)
    code, out, err = run_cli(rotate_argv(), monkeypatch)
    assert code == 1
    assert_one_line_without_secrets(out, err, *([value] if value else []))
    assert connects == []


@pytest.mark.parametrize(
    ("active", "version"),
    [("1", "1"), ("3", "3"), ("3", "2")],
    ids=["equal_default", "equal", "below"],
)
def test_version_not_above_active_is_refused_before_connect(
    monkeypatch: pytest.MonkeyPatch,
    connects: list[object],
    active: str,
    version: str,
) -> None:
    monkeypatch.setenv("SQLPLUS_SECRET_KEY_VERSION", active)
    code, out, err = run_cli(rotate_argv(version), monkeypatch)
    assert code == 1
    assert err == (
        "sqlplus: secrets rotate: --new-key-version must be greater than"
        " the active key version\n"
    )
    assert_one_line_without_secrets(out, err)
    assert connects == []


def test_malformed_active_version_aborts_every_command(
    monkeypatch: pytest.MonkeyPatch, connects: list[object]
) -> None:
    monkeypatch.setenv("SQLPLUS_SECRET_KEY_VERSION", "01")
    for argv in (rotate_argv(), ["sessions", "revoke-all"]):
        code, out, err = run_cli(argv, monkeypatch)
        assert code == 1
        assert out == ""
        assert err.startswith("SQLPLUS_SECRET_KEY_VERSION must be")
        assert "01" not in err
    assert connects == []


@pytest.mark.parametrize(
    "argv",
    [
        ["secrets"],
        ["secrets", "rotate"],
        ["secrets", "rotate", "--new-key-version", "2"],
        ["secrets", "rotate", "--new-key-env", NEW_ENV],
        rotate_argv() + ["--new-key", NEW_KEY],
    ],
    ids=["no_subcommand", "no_args", "no_env", "no_version", "key_in_argv"],
)
def test_rotate_argument_errors_are_one_line_without_values(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    code, out, err = run_cli(argv, monkeypatch)
    assert code == 2
    assert out == ""
    assert err.count("\n") == 1 and "--help" in err
    assert NEW_KEY not in err and NEW_ENV not in err


def test_rotate_help_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, err = run_cli(["secrets", "rotate", "--help"], monkeypatch)
    assert code == 0
    assert out.startswith("usage: sqlplus secrets rotate")
    assert err == ""


# --- S2b3 nit 1: the generic failure names the full command path ----------------


class _DeadlockConnection:
    def __enter__(self) -> _DeadlockConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, *args: object, **kwargs: object):
        raise psycopg.errors.DeadlockDetected("deadlock host=cli-host-sentinel")


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["sessions", "revoke-all"], "sessions revoke-all"),
        (["admin", "reset-link", "--login", s2b3.ADMIN_LOGIN], "admin reset-link"),
        (
            [
                "admin",
                "create",
                "--login",
                s2b3.ADMIN_LOGIN,
                "--display-name",
                "Root Admin",
                "--password-stdin",
            ],
            "admin create",
        ),
        (rotate_argv(), "secrets rotate"),
    ],
    ids=["revoke_all", "reset_link", "create", "rotate"],
)
def test_generic_failure_names_the_full_command_path(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], command: str
) -> None:
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", s2b3.ORIGIN)
    monkeypatch.setenv(NEW_ENV, NEW_KEY)
    monkeypatch.setattr(
        cli.psycopg, "connect", lambda *args, **kwargs: _DeadlockConnection()
    )
    code, out, err = run_cli(argv, monkeypatch, stdin=s2b3.ADMIN_PASSWORD)
    assert code == 1
    assert out == ""
    assert err == f"sqlplus: {command} failed\n"
    for secret in ("cli-host-sentinel", "deadlock", SENTINEL_SECRET_KEY, NEW_KEY):
        assert secret not in err


# --- S2b3 nit 2: Ctrl+C is one line and exit 130 --------------------------------


def _interrupt(*args: object, **kwargs: object) -> None:
    raise KeyboardInterrupt


def test_ctrl_c_at_the_password_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.getpass, "getpass", _interrupt)
    argv = ["admin", "create", "--login", "root", "--display-name", "Root"]
    code, out, err = run_cli(argv, monkeypatch)
    assert code == 130
    assert out == ""
    assert err == "sqlplus: interrupted\n"


@pytest.mark.parametrize(
    "argv",
    [["sessions", "revoke-all"], rotate_argv()],
    ids=["revoke_all", "rotate"],
)
def test_ctrl_c_during_an_operator_command(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    monkeypatch.setenv(NEW_ENV, NEW_KEY)
    monkeypatch.setattr(cli.psycopg, "connect", _interrupt)
    code, out, err = run_cli(argv, monkeypatch)
    assert code == 130
    assert out == ""
    assert err == "sqlplus: interrupted\n"

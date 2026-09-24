"""Console entrypoint: `sqlplus serve` and the security operations CLI.

The operator commands (docs/API.md «Users», «Security operations CLI»;
docs/SECURITY.md SI-16) use sync psycopg with `SQLPLUS_DATABASE_URL`.
Exit 0 on success; any failure is a non-zero exit with one stderr line.
No password, hash, token, key or DSN ever reaches the output.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import NoReturn
from urllib.parse import quote

import psycopg
import uvicorn
from psycopg.conninfo import make_conninfo

from sqlplus import reset_tokens
from sqlplus.app import create_app
from sqlplus.clock import rfc3339, utc_now
from sqlplus.config import Settings, SettingsError, load_settings
from sqlplus.db import silence_psycopg_loggers
from sqlplus.keys import decode_master_key
from sqlplus.loop import install_windows_selector_event_loop_policy, loop_factory
from sqlplus.passwords import MAX_PASSWORD_CHARS, Passwords, violates_password_policy
from sqlplus.strict_json import is_contract_text

# Access log is application-owned JSON on stdout. uvicorn/uvicorn.error stay
# on stderr so bind/lifespan failures remain visible.
UVICORN_LOG_CONFIG: dict[str, object] = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "()": "uvicorn.logging.DefaultFormatter",
            "fmt": "%(levelprefix)s %(message)s",
            "use_colors": False,
        },
    },
    "handlers": {
        "default": {
            "formatter": "default",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
        },
        "access_null": {"class": "logging.NullHandler"},
    },
    "loggers": {
        "uvicorn": {
            "handlers": ["default"],
            "level": "WARNING",
            "propagate": False,
        },
        "uvicorn.error": {"level": "WARNING"},
        "uvicorn.access": {
            "handlers": ["access_null"],
            "level": "CRITICAL",
            "propagate": False,
        },
    },
}


# A policy-sized password in UTF-8 (at most 4 bytes per character) plus one
# `\r\n` terminator.
MAX_PASSWORD_STDIN_BYTES = 4 * MAX_PASSWORD_CHARS + 2
POLICY_MESSAGE = "admin create: the password must be 15..1024 characters"
LOGIN_EXISTS_MESSAGE = "admin create: the login already exists"


class CliError(Exception):
    """A safe one-line failure; the message never carries a secret."""


class SafeArgumentParser(argparse.ArgumentParser):
    """An argument error is one stderr line that never echoes argv.

    argparse's own message repeats the offending value (a password typed
    into argv, an invalid integer) and the whole usage. `add_subparsers`
    inherits this class, so every subcommand fails the same way; `prog` is
    built from declared names only. `--help` is untouched.
    """

    def error(self, message: str) -> NoReturn:
        self.exit(2, f"{self.prog}: invalid arguments; see {self.prog} --help\n")


def build_parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(prog="sqlplus")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_p = sub.add_parser("serve", help="Run the HTTP API")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)

    admin_p = sub.add_parser("admin", help="Security operations on users")
    admin_sub = admin_p.add_subparsers(dest="admin_command", required=True)
    create_p = admin_sub.add_parser("create", help="Create the first admin")
    create_p.add_argument("--login", required=True)
    create_p.add_argument("--display-name", required=True)
    create_p.add_argument(
        "--password-stdin",
        dest="password_stdin",
        action="store_true",
        help="Read the password from stdin, never from argv",
    )
    link_p = admin_sub.add_parser("reset-link", help="Issue a one-time reset link")
    link_p.add_argument("--login", required=True)
    link_p.add_argument(
        "--expires-in-seconds",
        dest="expires_in_seconds",
        type=int,
        default=reset_tokens.DEFAULT_LIFETIME_S,
    )

    sessions_p = sub.add_parser("sessions", help="Session maintenance")
    sessions_sub = sessions_p.add_subparsers(dest="sessions_command", required=True)
    sessions_sub.add_parser("revoke-all", help="Revoke every unrevoked session")
    return parser


def run_serve(*, host: str, port: int) -> None:
    install_windows_selector_event_loop_policy()
    silence_psycopg_loggers()
    settings = load_settings()
    app = create_app(settings)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        log_config=UVICORN_LOG_CONFIG,
        loop="none",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    asyncio.run(server.serve(), loop_factory=loop_factory)


def _connect(settings: Settings, label: str) -> psycopg.Connection:
    """A sync connection bounded by the ready timeout, like the pool.

    Only a failed connect is "unavailable": after it, an OperationalError
    can be a deadlock, lock timeout or cancel and stays a generic failure.
    """
    silence_psycopg_loggers()
    connect_timeout = max(1, int(settings.ready_timeout_s))
    conninfo = make_conninfo(
        settings.database_url.get_secret_value(),
        connect_timeout=connect_timeout,
    )
    try:
        return psycopg.connect(conninfo)
    except psycopg.OperationalError:
        # The driver text can name the host, port or user: one safe line.
        raise CliError(f"{label}: the assist database is unavailable") from None


def _require_text(value: str, what: str) -> None:
    """The HTTP text rule (strict JSON): what HTTP could never send is refused."""
    if not is_contract_text(value):
        raise CliError(f"{what} must be valid UTF-8 text without U+0000")


def _read_password(stdin_mode: bool) -> str:
    """The password comes from stdin or an interactive prompt, never argv."""
    if stdin_mode:
        # Bytes, not the locale's text decoding: the stored password must be
        # the UTF-8 a browser sends later. One byte past the bound tells an
        # over-long input apart without reading the rest.
        data = sys.stdin.buffer.read(MAX_PASSWORD_STDIN_BYTES + 1)
        if len(data) > MAX_PASSWORD_STDIN_BYTES:
            raise CliError(POLICY_MESSAGE)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise CliError("admin create: the password is not valid UTF-8") from None
        # `echo` adds one line terminator that is not part of the password.
        if text.endswith("\r\n"):
            return text[:-2]
        return text.removesuffix("\n")
    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        raise CliError("admin create: the passwords do not match")
    return first


def _admin_create(args: argparse.Namespace) -> int:
    settings = load_settings()
    _require_text(args.login, "admin create: --login")
    _require_text(args.display_name, "admin create: --display-name")
    # Never looser than the DDL (`login = btrim(login)`, 1..128;
    # `char_length(btrim(display_name))` 1..256): str.strip() removes every
    # character btrim() removes, so no CHECK violation can reach the insert.
    if not 1 <= len(args.login) <= 128 or args.login != args.login.strip():
        raise CliError(
            "admin create: login must be 1..128 characters"
            " without surrounding whitespace"
        )
    name = args.display_name
    if not 1 <= len(name) <= 256 or name != name.strip():
        raise CliError(
            "admin create: display name must be 1..256 characters"
            " without surrounding whitespace"
        )
    password = _read_password(args.password_stdin)
    # A password HTTP login could never carry would lock the admin out.
    _require_text(password, "admin create: the password")
    if violates_password_policy(password):
        raise CliError(POLICY_MESSAGE)
    encoded = Passwords().hash(password)
    with _connect(settings, "admin create") as conn:
        try:
            with conn.transaction():
                row = conn.execute(
                    "SELECT 1 FROM app_user WHERE lower(login) = lower(%(login)s)",
                    {"login": args.login},
                ).fetchone()
                if row is not None:
                    # Nothing is created; the value never reaches the output.
                    raise CliError(LOGIN_EXISTS_MESSAGE)
                conn.execute(
                    "INSERT INTO app_user"
                    " (login, display_name, role, password_hash, is_active)"
                    " VALUES (%(login)s, %(display_name)s, 'admin', %(hash)s, true)",
                    {"login": args.login, "display_name": name, "hash": encoded},
                )
        except psycopg.errors.UniqueViolation:
            # A concurrent create won the race on app_user_login_ci_uq.
            raise CliError(LOGIN_EXISTS_MESSAGE) from None
    return 0


def _admin_reset_link(args: argparse.Namespace) -> int:
    settings = load_settings()
    _require_text(args.login, "admin reset-link: --login")
    if settings.public_origin is None:
        raise CliError(
            "admin reset-link requires SQLPLUS_PUBLIC_ORIGIN"
            " (https://host[:port]) to build the reset URL"
        )
    lifetime = args.expires_in_seconds
    if not reset_tokens.MIN_LIFETIME_S <= lifetime <= reset_tokens.MAX_LIFETIME_S:
        raise CliError(
            "admin reset-link: --expires-in-seconds must be in"
            f" {reset_tokens.MIN_LIFETIME_S}..{reset_tokens.MAX_LIFETIME_S}"
        )
    master = decode_master_key(settings.secret_key.get_secret_value())
    if master is None:
        # Unreachable through load_settings (decision D7).
        raise CliError("admin reset-link: SQLPLUS_SECRET_KEY is malformed")
    with _connect(settings, "admin reset-link") as conn:
        row = conn.execute(
            "SELECT id, password_changed_at, password_hash FROM app_user"
            " WHERE lower(login) = lower(%(login)s)",
            {"login": args.login},
        ).fetchone()
    if row is None:
        raise CliError("admin reset-link: unknown login")
    # The hash is bound into the MAC (decision D13) and never leaves here.
    user_id, password_changed_at, password_hash = row
    now = utc_now()
    exp_unix = reset_tokens.unix_micros(now) // 1_000_000 + lifetime
    token = reset_tokens.issue(
        master,
        int(user_id),
        exp_unix,
        reset_tokens.unix_micros(password_changed_at),
        password_hash,
    )
    # The printed expiry is the token's own deadline, not a second reading.
    expires_at = datetime.fromtimestamp(exp_unix, tz=timezone.utc)
    # The link is the intended output of this command and goes nowhere else.
    print(f"{settings.public_origin}/login#reset_token={quote(token, safe='')}")
    print(rfc3339(expires_at))
    return 0


def _sessions_revoke_all(args: argparse.Namespace) -> int:
    """Revoke every session with `revoked_at IS NULL`, expired ones included.

    The documented lock order holds: every app_user row first (by id), then
    the session rows, so a concurrent password change, reset or logout-all
    cannot deadlock with the bulk update. `greatest(now, created_at)` keeps
    session_time_order_ck when this host's clock is behind the API host's.
    """
    settings = load_settings()
    with _connect(settings, "sessions revoke-all") as conn:
        with conn.transaction():
            conn.execute("SELECT id FROM app_user ORDER BY id FOR UPDATE")
            revoked = conn.execute(
                "UPDATE session SET revoked_at = greatest(%(now)s, created_at)"
                " WHERE revoked_at IS NULL",
                {"now": utc_now()},
            ).rowcount
    print(int(revoked))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        # `--help` (0) or SafeArgumentParser.error (2): already printed.
        return exc.code if isinstance(exc.code, int) else 2
    if args.command == "serve":
        try:
            run_serve(host=args.host, port=args.port)
        except SettingsError:
            return 1
        except SystemExit as exc:
            code = exc.code
            if code is None:
                return 0
            if isinstance(code, int):
                return code
            return 1
        return 0
    try:
        if args.command == "admin":
            if args.admin_command == "create":
                return _admin_create(args)
            return _admin_reset_link(args)
        return _sessions_revoke_all(args)
    except SettingsError:
        # load_settings already printed its one stderr line.
        return 1
    except CliError as exc:
        print(f"sqlplus: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # A traceback could name the DSN, SQL or row data; one safe line.
        print(f"sqlplus: {args.command} failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

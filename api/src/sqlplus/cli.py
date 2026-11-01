"""Console entrypoint: `sqlplus serve` and the security operations CLI.

The operator commands (docs/API.md «Users», «Security operations CLI»;
docs/SECURITY.md SI-16) use sync psycopg with `SQLPLUS_DATABASE_URL`;
`maintenance purge` runs the async batch of the admin purge route. The
`maintenance` commands read only the DSN and the ready timeout
(load_database_settings): a timer runs them while the api may be down.
Exit 0 on success; any failure is a non-zero exit with one stderr line.
No password, hash, token, key or DSN ever reaches the output.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hmac
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import FrameType
from typing import NoReturn
from urllib.parse import quote

import psycopg
import uvicorn
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from starlette.types import ASGIApp

from sqlplus import observability, reset_tokens, revision_git
from sqlplus import secrets as secret_store
from sqlplus.app import create_app
from sqlplus.clock import rfc3339, utc_now
from sqlplus.config import (
    KEY_FORM,
    KEY_VERSION_FORM,
    DatabaseSettings,
    Settings,
    SettingsError,
    load_database_settings,
    load_settings,
)
from sqlplus.db import application_head_revision, silence_psycopg_loggers
from sqlplus.execution.runs import reap_runs
from sqlplus.jcs import canonicalize
from sqlplus.keys import decode_master_key, parse_key_version
from sqlplus.loop import install_windows_selector_event_loop_policy, loop_factory
from sqlplus.passwords import MAX_PASSWORD_CHARS, Passwords, violates_password_policy
from sqlplus.retention import ENTITIES, RetentionPolicyMissing, purge_batch
from sqlplus.routes.base import SLUG_REGEX
from sqlplus.strict_json import is_contract_text
from sqlplus.web_shell import ShellOrApi, WebShell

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
ENV_NAME_RE = re.compile(r"[A-Z_][A-Z0-9_]{0,127}")
# Where `sqlplus serve` listens by default; `maintenance alerts` asks there.
SERVE_HOST = "127.0.0.1"
SERVE_PORT = 8000
INTERRUPTED_EXIT = 130
ROTATE = "secrets rotate"
ROTATE_OPEN_FAILED = (
    f"{ROTATE}: an envelope does not open with the current key; nothing was changed"
)
ROTATE_FOREIGN_VERSION = (
    f"{ROTATE}: an envelope carries a key_version other than the active"
    " version; nothing was changed"
)
# The highest stored key_version as numeric: the CHECK allows any digits.
_MAX_STORED_VERSION_SQL = (
    "SELECT max(v) FROM ("
    "SELECT (secret_payload ->> 'key_version')::numeric AS v FROM connection"
    " WHERE secret_provider = 'local_aead'"
    " UNION ALL"
    " SELECT (auth_ref ->> 'key_version')::numeric FROM extension"
    " WHERE auth_ref IS NOT NULL) stored"
)
# (table, column) -> (lock and read, update, control read).
_ROTATE_SQL = {
    ("connection", "secret_payload"): (
        "SELECT id, secret_payload FROM connection"
        " WHERE secret_provider = 'local_aead' ORDER BY id FOR UPDATE",
        "UPDATE connection SET secret_payload = %(envelope)s WHERE id = %(id)s",
        "SELECT id, secret_payload FROM connection WHERE id = ANY(%(ids)s) ORDER BY id",
    ),
    ("extension", "auth_ref"): (
        "SELECT id, auth_ref FROM extension"
        " WHERE auth_ref IS NOT NULL ORDER BY id FOR UPDATE",
        "UPDATE extension SET auth_ref = %(envelope)s WHERE id = %(id)s",
        "SELECT id, auth_ref FROM extension WHERE id = ANY(%(ids)s) ORDER BY id",
    ),
}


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
    serve_p.add_argument("--host", default=SERVE_HOST)
    serve_p.add_argument("--port", type=int, default=SERVE_PORT)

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

    secrets_p = sub.add_parser("secrets", help="Secret envelope maintenance")
    secrets_sub = secrets_p.add_subparsers(dest="secrets_command", required=True)
    rotate_p = secrets_sub.add_parser(
        "rotate", help="Re-encrypt every local secret envelope with a new key"
    )
    # A string, not type=int: int() accepts "+2", " 2", "02" and "2_0".
    rotate_p.add_argument("--new-key-version", dest="new_key_version", required=True)
    rotate_p.add_argument(
        "--new-key-env",
        dest="new_key_env",
        required=True,
        help="Name of the environment variable holding the new key",
    )
    revisions_p = sub.add_parser("revisions", help="Portable sealed revisions")
    revisions_sub = revisions_p.add_subparsers(dest="revisions_command", required=True)
    export_p = revisions_sub.add_parser("export", help="Export a sealed revision")
    export_p.add_argument("--slug", required=True)
    export_p.add_argument("--revision-id", required=True)
    export_p.add_argument("--output", required=True)
    export_all_p = revisions_sub.add_parser(
        "export-all", help="Export every sealed revision into a directory"
    )
    export_all_p.add_argument("--output-dir", dest="output_dir", required=True)
    import_p = revisions_sub.add_parser("import", help="Import a sealed revision")
    import_p.add_argument("--input", required=True)
    import_p.add_argument("--connection-id", required=True)
    import_p.add_argument("--owner-id", required=True)

    maintenance_p = sub.add_parser("maintenance", help="Scheduled maintenance")
    maintenance_sub = maintenance_p.add_subparsers(
        dest="maintenance_command", required=True
    )
    maintenance_sub.add_parser(
        "reap", help="Abort running runs past their deadline and grace"
    )
    purge_p = maintenance_sub.add_parser(
        "purge", help="Delete terminal runs and sessions past retention"
    )
    purge_p.add_argument(
        "--batch-size", dest="batch_size", type=_purge_count, default=1000
    )
    purge_p.add_argument(
        "--max-batches", dest="max_batches", type=_purge_count, default=100
    )
    purge_p.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Count the first batch of each entity, delete nothing",
    )
    metrics_p = maintenance_sub.add_parser(
        "metrics", help="Count runs by connection, kind, status and error class"
    )
    metrics_p.add_argument(
        "--window-minutes",
        dest="window_minutes",
        type=_window_minutes,
        default=15,
        help="Terminal runs finished in the last N minutes, 1..1440",
    )
    alerts_p = maintenance_sub.add_parser(
        "alerts", help="Evaluate the alerts; exit 1 unless every one is ok"
    )
    alerts_p.add_argument(
        "--api-url",
        dest="api_url",
        type=_api_origin,
        default=f"http://{SERVE_HOST}:{SERVE_PORT}",
        help="Origin where sqlplus serve listens, without a path",
    )
    return parser


def _purge_count(value: str) -> int:
    """1..10000 in canonical digits: int() accepts "+2", " 2" and "2_0"."""
    if re.fullmatch(r"[1-9][0-9]{0,4}", value) is None or int(value) > 10_000:
        raise argparse.ArgumentTypeError("invalid count")
    return int(value)


def _window_minutes(value: str) -> int:
    """1..1440 in canonical digits: a metrics query spans at most a day."""
    if (
        re.fullmatch(r"[1-9][0-9]{0,3}", value) is None
        or int(value) > observability.MAX_WINDOW_MINUTES
    ):
        raise argparse.ArgumentTypeError("invalid window")
    return int(value)


def _api_origin(value: str) -> observability.ApiOrigin:
    try:
        return observability.parse_api_origin(value)
    except ValueError:
        raise argparse.ArgumentTypeError("invalid origin") from None


class DrainingServer(uvicorn.Server):
    def __init__(
        self, config: uvicorn.Config, app: object, *, grace_seconds: float = 30.0
    ) -> None:
        super().__init__(config)
        self._app = app
        self._grace_seconds = grace_seconds
        self._drain_task: asyncio.Task[None] | None = None

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        if self._drain_task is None:
            supervisor = self._app.state.run_supervisor
            if supervisor is not None:
                supervisor.draining = True
            self._drain_task = asyncio.create_task(self._drain_then_exit())

    async def _drain_then_exit(self) -> None:
        try:
            supervisor = self._app.state.run_supervisor
            if supervisor is not None:
                await supervisor.drain(self._grace_seconds)
        finally:
            self.should_exit = True


def run_serve(*, host: str, port: int) -> None:
    install_windows_selector_event_loop_policy()
    silence_psycopg_loggers()
    settings = load_settings()
    app = create_app(settings)
    asgi: ASGIApp = app
    if settings.web_root is not None:
        # Same rule as the API's HSTS: the configured origin, never a header.
        origin = settings.public_origin or ""
        shell = WebShell(settings.web_root, hsts=origin.startswith("https://"))
        asgi = ShellOrApi(app, shell)
    config = uvicorn.Config(
        asgi,
        host=host,
        port=port,
        access_log=False,
        log_config=UVICORN_LOG_CONFIG,
        loop="none",
        lifespan="on",
        timeout_graceful_shutdown=4,
    )
    server = DrainingServer(config, app)

    async def serve() -> None:
        if sys.platform == "win32" and not isinstance(
            asyncio.get_running_loop(), asyncio.SelectorEventLoop
        ):
            raise RuntimeError("SQLplus requires a Windows SelectorEventLoop")
        await server.serve()

    asyncio.run(serve(), loop_factory=loop_factory)


def _connect(settings: Settings | DatabaseSettings, label: str) -> psycopg.Connection:
    """A sync connection bounded by the ready timeout, like the pool.

    Only a failed connect is "unavailable": after it, an OperationalError
    can be a deadlock, lock timeout or cancel and stays a generic failure.
    """
    silence_psycopg_loggers()
    try:
        return psycopg.connect(_conninfo(settings))
    except psycopg.OperationalError:
        # The driver text can name the host, port or user: one safe line.
        raise CliError(f"{label}: the assist database is unavailable") from None


async def _connect_async(
    settings: Settings | DatabaseSettings, label: str
) -> psycopg.AsyncConnection:
    """`_connect` for the async batch the admin purge route also runs."""
    silence_psycopg_loggers()
    try:
        return await psycopg.AsyncConnection.connect(_conninfo(settings))
    except psycopg.OperationalError:
        raise CliError(f"{label}: the assist database is unavailable") from None


def _conninfo(settings: Settings | DatabaseSettings) -> str:
    return make_conninfo(
        settings.database_url.get_secret_value(),
        connect_timeout=max(1, int(settings.ready_timeout_s)),
    )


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
            "SELECT id, password_changed_at, password_hash, reset_epoch"
            " FROM app_user WHERE lower(login) = lower(%(login)s)",
            {"login": args.login},
        ).fetchone()
    if row is None:
        raise CliError("admin reset-link: unknown login")
    # The hash is bound into the MAC (decision D13) and never leaves here.
    user_id, password_changed_at, password_hash, reset_epoch = row
    now = utc_now()
    exp_unix = reset_tokens.unix_micros(now) // 1_000_000 + lifetime
    token = reset_tokens.issue(
        master,
        int(user_id),
        exp_unix,
        reset_tokens.unix_micros(password_changed_at),
        password_hash,
        reset_epoch=reset_epoch,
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
    Raising every `reset_epoch` retires the outstanding reset links too: a
    link minted through a compromised session must not outlive the incident
    response (S12-AUTH-02). The output stays the revoked session count.
    """
    settings = load_settings()
    with _connect(settings, "sessions revoke-all") as conn:
        with conn.transaction():
            conn.execute("SELECT id FROM app_user ORDER BY id FOR UPDATE")
            conn.execute("UPDATE app_user SET reset_epoch = reset_epoch + 1")
            revoked = conn.execute(
                "UPDATE session SET revoked_at = greatest(%(now)s, created_at)"
                " WHERE revoked_at IS NULL",
                {"now": utc_now()},
            ).rowcount
    print(int(revoked))
    return 0


def _rotate_keyrings(
    args: argparse.Namespace, settings: Settings
) -> tuple[secret_store.Keyring, secret_store.Keyring]:
    """Validate every argument before the database is touched."""
    new_version = parse_key_version(args.new_key_version)
    if new_version is None:
        raise CliError(f"{ROTATE}: --new-key-version {KEY_VERSION_FORM}")
    if ENV_NAME_RE.fullmatch(args.new_key_env) is None:
        raise CliError(
            f"{ROTATE}: --new-key-env must name an environment variable"
            " matching ^[A-Z_][A-Z0-9_]{0,127}$"
        )
    current_master = decode_master_key(settings.secret_key.get_secret_value())
    if current_master is None:
        # Unreachable through load_settings (decision D7).
        raise CliError(f"{ROTATE}: SQLPLUS_SECRET_KEY is malformed")
    new_master = decode_master_key(os.environ.get(args.new_key_env) or "")
    if new_master is None:
        # Neither the variable name nor its value reaches the output.
        raise CliError(f"{ROTATE}: the key named by --new-key-env {KEY_FORM}")
    if hmac.compare_digest(new_master, current_master):
        raise CliError(f"{ROTATE}: the new key must differ from the current key")
    if new_version <= settings.secret_key_version:
        raise CliError(
            f"{ROTATE}: --new-key-version must be greater than the active key version"
        )
    current = secret_store.Keyring(current_master, settings.secret_key_version)
    return current, secret_store.Keyring(new_master, new_version)


def _secrets_rotate(args: argparse.Namespace) -> int:
    """Re-encrypt every local envelope in one transaction (API.md, SI-15).

    The exclusive maintenance lock is tried, never awaited. Every envelope
    must carry the active version and open with the current key and its row
    AAD; any failure rolls everything back. After commit every rotated row
    is decrypted with the new key as a control.
    """
    settings = load_settings()
    current, new = _rotate_keyrings(args, settings)
    rotated: dict[tuple[str, str], list[int]] = {}
    with _connect(settings, ROTATE) as conn:
        with conn.transaction():
            locked = conn.execute(
                "SELECT pg_try_advisory_xact_lock(%(key)s)",
                {"key": secret_store.MAINTENANCE_LOCK_KEY},
            ).fetchone()
            if locked is None or locked[0] is not True:
                raise CliError(f"{ROTATE}: maintenance lock is held")
            stored = conn.execute(_MAX_STORED_VERSION_SQL).fetchone()
            if stored is not None and stored[0] is not None:
                if new.version <= stored[0]:
                    raise CliError(
                        f"{ROTATE}: --new-key-version must be greater than"
                        " every stored key_version"
                    )
            rows = {
                location: conn.execute(sql[0]).fetchall()
                for location, sql in _ROTATE_SQL.items()
            }
            # Versions first: a foreign or mixed set decrypts nothing.
            for location_rows in rows.values():
                for _row_id, envelope in location_rows:
                    try:
                        version = secret_store.envelope_version(envelope)
                    except secret_store.SecretsUnavailable:
                        raise CliError(ROTATE_OPEN_FAILED) from None
                    if version != current.version:
                        raise CliError(ROTATE_FOREIGN_VERSION)
            for (table, column), location_rows in rows.items():
                update_sql = _ROTATE_SQL[(table, column)][1]
                ids: list[int] = []
                for raw_id, envelope in location_rows:
                    row_id = int(raw_id)
                    try:
                        plaintext = secret_store.open(
                            current, table, row_id, column, envelope
                        )
                    except secret_store.SecretsUnavailable:
                        raise CliError(ROTATE_OPEN_FAILED) from None
                    sealed = secret_store.seal(new, table, row_id, column, plaintext)
                    conn.execute(update_sql, {"envelope": Jsonb(sealed), "id": row_id})
                    ids.append(row_id)
                rotated[(table, column)] = ids
        try:
            _control_decrypt(conn, new, rotated)
        except Exception:
            raise CliError(
                f"{ROTATE}: committed, but the control decrypt with the new key failed"
            ) from None
    connections = len(rotated[("connection", "secret_payload")])
    extensions = len(rotated[("extension", "auth_ref")])
    print(
        f"rotated key_version {current.version} -> {new.version}:"
        f" connections={connections} extensions={extensions}"
    )
    return 0


def _control_decrypt(
    conn: psycopg.Connection,
    keyring: secret_store.Keyring,
    rotated: dict[tuple[str, str], list[int]],
) -> None:
    """Every rotated row is still there and opens with the new key."""
    for (table, column), ids in rotated.items():
        read_sql = _ROTATE_SQL[(table, column)][2]
        rows = conn.execute(read_sql, {"ids": ids}).fetchall()
        if [int(row_id) for row_id, _envelope in rows] != ids:
            raise secret_store.SecretsUnavailable
        for row_id, envelope in rows:
            secret_store.open(keyring, table, int(row_id), column, envelope)


def _positive_bigint(value: str, label: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise CliError(f"{label}: invalid id")
    result = int(value)
    if result > 9_223_372_036_854_775_807:
        raise CliError(f"{label}: invalid id")
    return result


def _write_revision_file(path: Path, payload: dict[str, object]) -> None:
    contents = canonicalize(payload).encode("utf-8")
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


_GIT_EXPORT_UPSERT = (
    "INSERT INTO git_export (revision_id, path) VALUES (%s, %s) "
    "ON CONFLICT (revision_id) DO UPDATE SET "
    "exported_at = clock_timestamp(), path = EXCLUDED.path"
)


def _revisions_export(args: argparse.Namespace) -> int:
    settings = load_settings()
    _require_text(args.slug, "revisions export: --slug")
    _require_text(args.output, "revisions export: --output")
    revision_id = _positive_bigint(args.revision_id, "revisions export")
    output = Path(args.output).resolve()
    output_text = str(output)
    if not 1 <= len(output_text) <= 1024:
        raise CliError("revisions export: output path is too long")
    with _connect(settings, "revisions export") as conn:
        try:
            payload = revision_git.export_payload(conn, args.slug, revision_id)
        except revision_git.RevisionGitError as exc:
            raise CliError(str(exc)) from None
    _write_revision_file(output, payload)
    with _connect(settings, "revisions export") as conn:
        conn.execute(_GIT_EXPORT_UPSERT, (revision_id, output_text))
    return 0


def _revisions_export_all(args: argparse.Namespace) -> int:
    """Export every sealed revision to DIR/<slug>/<revision id>.json.

    Each file goes the way of `revisions export`: canonical, written beside
    and replaced atomically, then recorded in git_export and committed.
    Revisions are immutable, so one recorded at the same path whose file is
    there is skipped. One canonical JSON line with the counts.
    """
    label = "revisions export-all"
    settings = load_settings()
    _require_text(args.output_dir, f"{label}: --output-dir")
    root = Path(args.output_dir).resolve()
    # An empty value would be the working directory.
    if args.output_dir == "" or not root.is_dir():
        raise CliError(f"{label}: --output-dir is not a directory")
    exported = skipped = 0
    with _connect(settings, label) as conn:
        rows = conn.execute(
            "SELECT r.slug, v.id, g.path FROM report_revision v "
            "JOIN report r ON r.id = v.report_id "
            "LEFT JOIN git_export g ON g.revision_id = v.id ORDER BY v.id"
        ).fetchall()
        for slug, revision_id, recorded in rows:
            # report_slug_shape_ck holds slugs to this shape, one file name
            # without a dot, and report_slug_ci_uq keeps them apart without
            # case; checked again before a path is built from one.
            if re.fullmatch(SLUG_REGEX, slug) is None:
                raise CliError(f"{label}: a report slug is not a file name")
            output = root / slug / f"{revision_id}.json"
            output_text = str(output)
            if len(output_text) > 1024:
                raise CliError(f"{label}: output path is too long")
            if recorded == output_text and output.is_file():
                skipped += 1
                continue
            # The row read above is still there: report_revision_immutable_trg
            # refuses DELETE as well as UPDATE.
            payload = revision_git.export_payload(conn, slug, revision_id)
            output.parent.mkdir(exist_ok=True)
            _write_revision_file(output, payload)
            conn.execute(_GIT_EXPORT_UPSERT, (revision_id, output_text))
            conn.commit()
            exported += 1
    print(canonicalize({"exported": exported, "skipped": skipped}))
    return 0


def _revisions_import(args: argparse.Namespace) -> int:
    settings = load_settings()
    _require_text(args.input, "revisions import: --input")
    connection_id = _positive_bigint(args.connection_id, "revisions import")
    owner_id = _positive_bigint(args.owner_id, "revisions import")
    try:
        report, revision, bind_sql = revision_git.read_payload(Path(args.input))
        with _connect(settings, "revisions import") as conn:
            revision_git.import_payload(
                conn, report, revision, bind_sql, connection_id, owner_id
            )
    except revision_git.RevisionGitError as exc:
        raise CliError(str(exc)) from None
    return 0


def _maintenance_reap(args: argparse.Namespace) -> int:
    """Abort running runs past `deadline_at` + reaper grace (EXEC_PIPELINE §11.3).

    A live process finishes its own runs through the watcher; a run stays
    `running` after a crashed worker or a cleanup that outlasted the
    shutdown wait. A timer runs this; the output is the aborted run count.
    """
    settings = load_database_settings()
    with _connect(settings, "maintenance reap") as conn:
        aborted = reap_runs(conn)
    print(len(aborted))
    return 0


async def _purge_entities(
    settings: DatabaseSettings, *, batch_size: int, max_batches: int, dry_run: bool
) -> None:
    conn = await _connect_async(settings, "maintenance purge")
    async with conn:
        for entity in ENTITIES:
            batches = matched = deleted = 0
            while True:
                # Each batch is its own transaction with a fresh cutoff, as
                # in the admin route (DATA_MODEL Retention).
                async with conn.transaction():
                    try:
                        batch = await purge_batch(
                            conn,
                            entity=entity,
                            batch_size=batch_size,
                            dry_run=dry_run,
                            now=utc_now(),
                        )
                    except RetentionPolicyMissing:
                        raise CliError(
                            f"maintenance purge: no retention policy for {entity}"
                        ) from None
                batches += 1
                matched += batch.matched
                deleted += batch.deleted
                # Rows left but none deleted: a dry run, or rows another
                # purge holds; either way the next batch would be the same.
                if not batch.has_more or batch.deleted == 0 or batches == max_batches:
                    break
            # At once: a later failure must not hide what was deleted.
            line = {
                "entity": entity,
                "keep_days": batch.keep_days,
                "cutoff": rfc3339(batch.cutoff),
                "batches": batches,
                "matched": matched,
                "deleted": deleted,
                "has_more": batch.has_more,
            }
            print(canonicalize(line), flush=True)


def _maintenance_purge(args: argparse.Namespace) -> int:
    """Delete terminal runs and expired sessions past their retention policy.

    The batches of the admin purge (S10) for a timer: SKIP LOCKED never waits
    on a concurrent purge, and `--max-batches` bounds one invocation; rows
    left over go to the next one. One canonical JSON line per entity.
    """
    settings = load_database_settings()
    asyncio.run(
        _purge_entities(
            settings,
            batch_size=args.batch_size,
            max_batches=args.max_batches,
            dry_run=args.dry_run,
        ),
        loop_factory=loop_factory,
    )
    return 0


def _maintenance_metrics(args: argparse.Namespace) -> int:
    """Run counts of one snapshot for the journal of a timer (docs/OPS.md).

    Canonical JSON lines: the window, then terminal runs finished in it by
    connection, kind, status and error class, then running runs by
    connection and kind. Ids, enums, counts and times only. A lock on
    `run` held past the ready timeout, or a statement past its own bound,
    is one stderr line and exit 1 (observability.metrics).
    """
    settings = load_database_settings()
    with _connect(settings, "maintenance metrics") as conn:
        try:
            lines = observability.metrics(
                conn,
                timedelta(minutes=args.window_minutes),
                lock_timeout_s=settings.ready_timeout_s,
            )
        except (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled):
            raise CliError(
                "maintenance metrics: the run journal read timed out"
            ) from None
    for line in lines:
        print(canonicalize(line), flush=True)
    return 0


def _maintenance_alerts(args: argparse.Namespace) -> int:
    """The alerts of ARCHITECTURE §10, one canonical JSON line each.

    Out of process, so `assist_unavailable` fires while the api is down too.
    Exit 1 with one stderr line naming every alert that is not ok: the timer
    unit hands the failure to the operator's notifier (docs/OPS.md).
    """
    settings = load_database_settings()
    silence_psycopg_loggers()
    lines = observability.evaluate_alerts(
        _conninfo(settings),
        head=application_head_revision(),
        origin=args.api_url,
        timeout_s=settings.ready_timeout_s,
    )
    for line in lines:
        print(canonicalize(line), flush=True)
    failing = [str(line["alert"]) for line in lines if line["state"] != "ok"]
    if failing:
        raise CliError(f"maintenance alerts: not ok: {', '.join(failing)}")
    return 0


_COMMANDS = {
    ("admin", "create"): _admin_create,
    ("admin", "reset-link"): _admin_reset_link,
    ("sessions", "revoke-all"): _sessions_revoke_all,
    ("secrets", "rotate"): _secrets_rotate,
    ("revisions", "export"): _revisions_export,
    ("revisions", "export-all"): _revisions_export_all,
    ("revisions", "import"): _revisions_import,
    ("maintenance", "reap"): _maintenance_reap,
    ("maintenance", "purge"): _maintenance_purge,
    ("maintenance", "metrics"): _maintenance_metrics,
    ("maintenance", "alerts"): _maintenance_alerts,
}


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
    # The full command path from declared names only, never argv values.
    subcommand = getattr(args, f"{args.command}_command")
    command = f"{args.command} {subcommand}"
    try:
        return _COMMANDS[(args.command, subcommand)](args)
    except KeyboardInterrupt:
        # Ctrl+C at a prompt or mid-command; an open transaction rolled back.
        print("sqlplus: interrupted", file=sys.stderr)
        return INTERRUPTED_EXIT
    except SettingsError:
        # load_settings already printed its one stderr line.
        return 1
    except CliError as exc:
        print(f"sqlplus: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # A traceback could name the DSN, SQL or row data; one safe line.
        print(f"sqlplus: {command} failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

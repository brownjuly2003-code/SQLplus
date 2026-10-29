#!/usr/bin/env python3
"""CI (S14b2): the PostgreSQL service of ci.yml as a dev cluster.

The service container starts with trust authentication, so the workflow
carries no password. Run once per job against it, this script does what
env/pg_matrix.py does for a 17/18 cluster, without initdb and pg_ctl:

- the pgpass lines of env/pg_matrix.py (postgres, assist_app and
  northwind_ro on localhost and 127.0.0.1) with generated passwords that
  are never printed;
- the superuser password, then a pg_hba.conf with SCRAM for every role and
  address, as initdb --auth=scram-sha-256 leaves the dev clusters. Target
  connections require SCRAM (require_auth), and the wrong-password tests
  need a server that checks passwords;
- psql and pg_dump of the server major under --bin, the BINDIR of the
  service, where the recovery tests look for them;
- roles and assist (env/pg_init.sql), northwind, northwind_100k and
  northwind_1m (env/build_northwind.py), env/verify_env.py with and
  without --northwind.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_DIR = os.path.join(ROOT, "env")
if ENV_DIR not in sys.path:
    sys.path.insert(0, ENV_DIR)

import northwind_fetch as nw  # noqa: E402
import pg_matrix  # noqa: E402

HOST = "localhost"
# pg_hba.conf of the service once this script is done: no trust left.
HBA_LINES = (
    "local all all scram-sha-256",
    "host all all all scram-sha-256",
)
PASSWORD_VAR = "SQLPLUS_CI_PG_PASSWORD"
SWITCH_TIMEOUT_S = 15.0


class ServiceError(Exception):
    pass


def log(msg: str) -> None:
    sys.stderr.write("[sqlplus-ci-pg] %s\n" % msg)
    sys.stderr.flush()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Give the trust-auth PostgreSQL service of CI generated passwords "
            "in pgpass, SCRAM only, the roles, assist and the northwind "
            "databases."
        )
    )
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--major", type=int, choices=(16, 17, 18), default=16)
    parser.add_argument(
        "--bin",
        default=None,
        help="psql and pg_dump of that major (default /usr/lib/postgresql/<major>/bin)",
    )
    return parser.parse_args(argv)


def client_major(path: str) -> int:
    out = subprocess.run(
        [path, "-V"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=False,
    ).stdout
    match = re.search(r"\(PostgreSQL\) (\d+)", out)
    if not match:
        raise ServiceError("cannot read the version of %s" % path)
    return int(match.group(1))


def secure_script() -> str:
    """psql input: superuser password from the environment, then SCRAM only."""
    values = ", ".join("(%s)" % nw.sql_literal(line) for line in HBA_LINES)
    return (
        # An error never writes the statement, and so the password, to the
        # server log, which CI prints when the service stops.
        "SET log_min_error_statement = panic;\n"
        "\\getenv pw %s\n"
        "ALTER ROLE postgres PASSWORD :'pw';\n"
        "\\unset pw\n"
        "SELECT current_setting('hba_file') AS hba_file \\gset\n"
        "COPY (VALUES %s) TO :'hba_file';\n"
        "DO $$\n"
        "BEGIN\n"
        "  IF (SELECT count(*) FROM pg_hba_file_rules\n"
        "      WHERE error IS NULL AND auth_method = 'scram-sha-256') <> %d\n"
        "     OR EXISTS (SELECT 1 FROM pg_hba_file_rules\n"
        "      WHERE error IS NOT NULL OR auth_method <> 'scram-sha-256') THEN\n"
        "    RAISE EXCEPTION 'pg_hba.conf is not SCRAM only';\n"
        "  END IF;\n"
        "END\n"
        "$$;\n"
        "SELECT pg_reload_conf();\n" % (PASSWORD_VAR, values, len(HBA_LINES))
    )


def _psql(psql: str, port: int, extra_env: dict[str, str], **kwargs) -> int:
    env = {k: v for k, v in os.environ.items() if k != "PGPASSWORD"}
    env.update(extra_env)
    command = [psql, "-X", "-q", "-w", "-h", HOST, "-p", str(port), "-U", "postgres"]
    command += ["-d", "postgres", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=terse"]
    command += kwargs.pop("args", [])
    # Exit code only: nothing of the session reaches the CI log.
    return subprocess.run(
        command, env=env, stdout=subprocess.DEVNULL, check=False, **kwargs
    ).returncode


def secure(psql: str, port: int, password: str) -> None:
    code = _psql(psql, port, {PASSWORD_VAR: password}, input=secure_script(), text=True)
    if code != 0:
        raise ServiceError("setting the password and SCRAM failed with exit %d" % code)
    log("superuser password set, pg_hba.conf is SCRAM only (password not printed)")


def require_scram(psql: str, port: int, timeout_s: float | None = None) -> None:
    """Wait for the reload: no password fails, the pgpass password works."""
    deadline = time.monotonic() + (SWITCH_TIMEOUT_S if timeout_s is None else timeout_s)
    fd, empty = tempfile.mkstemp(prefix="pgpass-empty-")
    os.close(fd)
    try:
        while True:
            bare = _psql(psql, port, {"PGPASSFILE": empty}, args=["-c", "SELECT 1"])
            with_password = _psql(psql, port, {}, args=["-c", "SELECT 1"])
            if bare != 0 and with_password == 0:
                log("a connection without a password is refused")
                return
            if time.monotonic() >= deadline:
                raise ServiceError(
                    "after the reload: without a password exit %d, with pgpass "
                    "exit %d (expected nonzero and 0)" % (bare, with_password)
                )
            time.sleep(0.5)
    finally:
        os.remove(empty)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    bin_dir = args.bin or "/usr/lib/postgresql/%d/bin" % args.major
    try:
        psql = pg_matrix.tool(bin_dir, "psql")
        for path in (psql, pg_matrix.tool(bin_dir, "pg_dump")):
            found = client_major(path)
            if found != args.major:
                raise ServiceError(
                    "%s is PostgreSQL %d, not %d" % (path, found, args.major)
                )
        pgpass = nw.pgpass_path()
        pg_matrix.ensure_pgpass(pgpass, args.port, True)
        password = pg_matrix.exact_password(pgpass, HOST, args.port, "postgres", "*")
        if not password:
            raise ServiceError("pgpass has no postgres line for port %d" % args.port)
        secure(psql, args.port, password)
        require_scram(psql, args.port)
        pg_matrix.init_roles(psql, args.port, pgpass)
        pg_matrix.northwind(psql, args.port)
        pg_matrix.verify(psql, args.port, args.major)
        log("PostgreSQL %d ready on %s:%d" % (args.major, HOST, args.port))
        return 0
    except (
        ServiceError,
        pg_matrix.MatrixError,
        nw.FetchError,
        nw.PsqlError,
        OSError,
    ) as exc:
        log("ERROR: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

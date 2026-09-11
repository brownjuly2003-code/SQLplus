#!/usr/bin/env python3
"""Verify the SQLplus PostgreSQL 16 development environment.

Python 3.9 compatible, stdlib only. Passwords come from libpq pgpass
(%APPDATA%\\postgresql\\pgpass.conf on Windows, ~/.pgpass on macOS).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys

DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5432
DEFAULT_SUPERUSER = "postgres"
PROBE_TABLE = "public._sqlplus_probe"
PROBE_FN = "public._sqlplus_probe_fn"
PROBE_FN_NEW = "public._sqlplus_probe_fn_new"
ASSIST_TABLE = "public._sqlplus_assist_probe"
NORTHWIND_SETUP_CHECKS = (
    "northwind_ro_select_1",
    "northwind_ro_select_probe",
    "northwind_ro_create_temp_denied",
    "northwind_ro_insert_probe_denied",
    "northwind_ro_create_table_denied",
    "northwind_ro_execute_denied",
    "northwind_ro_execute_new_denied",
)

WIN_PSQL = r"C:\Program Files\PostgreSQL\16\bin\psql.exe"
MAC_PSQL = "/Applications/Postgres.app/Contents/Versions/16/bin/psql"
MAC_PSQL_USER = os.path.expanduser(
    "~/Applications/Postgres.app/Contents/Versions/16/bin/psql"
)


class Reporter(object):
    def __init__(self):
        self._rows = []

    def ok(self, name):
        self._rows.append((True, name, None))
        print("PASS %s" % name)
        sys.stdout.flush()

    def bad(self, name, reason):
        reason = _one_line(reason)
        self._rows.append((False, name, reason))
        print("FAIL %s: %s" % (name, reason))
        sys.stdout.flush()

    def counts(self):
        passed = sum(1 for ok, _, _ in self._rows if ok)
        failed = sum(1 for ok, _, _ in self._rows if not ok)
        return passed, failed

    def summary(self):
        passed, failed = self.counts()
        print("SUMMARY: %d passed, %d failed" % (passed, failed))
        sys.stdout.flush()
        return failed == 0 and passed > 0


class PsqlError(Exception):
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        msg = _one_line((stderr or "") + "\n" + (stdout or ""))
        Exception.__init__(self, msg or "psql exit %s" % returncode)


def _one_line(text):
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) > 300:
        text = text[:297] + "..."
    return text


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify SQLplus PostgreSQL 16 roles, grants and version."
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--superuser", default=DEFAULT_SUPERUSER)
    parser.add_argument(
        "--psql",
        default=None,
        help="psql binary (otherwise PATH, then known PG16 locations)",
    )
    return parser.parse_args(argv)


def find_psql(explicit=None):
    if explicit:
        if not os.path.isfile(explicit):
            raise FileNotFoundError("psql not found: %s" % explicit)
        return explicit
    found = shutil.which("psql")
    if found:
        return found
    for candidate in (WIN_PSQL, MAC_PSQL, MAC_PSQL_USER):
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        "psql not found on PATH or in PostgreSQL 16 default locations"
    )


def grants_sql_path():
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "pg_grants_northwind.sql"
    )


def is_permission_denied(stdout, stderr):
    text = "%s\n%s" % (stdout or "", stderr or "")
    match = re.search(r"\b42501\b", text)
    if match:
        return True, "42501"
    lowered = text.lower()
    if "permission denied" in lowered:
        return True, "permission denied"
    return False, _one_line(text) or "no error output"


def run_psql(
    psql, host, port, user, dbname, sql=None, sql_file=None, tuples_only=False
):
    cmd = [
        psql,
        "-X",
        "--no-psqlrc",
        "-h",
        host,
        "-p",
        str(port),
        "-U",
        user,
        "-d",
        dbname,
        "-v",
        "ON_ERROR_STOP=1",
        "-P",
        "pager=off",
    ]
    if tuples_only:
        cmd.extend(["-t", "-A", "-F", "|"])
    stdin_data = None
    if sql_file is not None:
        cmd.extend(["-f", sql_file])
    else:
        stdin_data = "\\set VERBOSITY verbose\n%s\n" % (sql or "")
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
            env=os.environ.copy(),
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise PsqlError(127, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or "psql timed out"
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        raise PsqlError(124, stdout, stderr)
    if proc.returncode != 0:
        raise PsqlError(proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout, proc.stderr


def _scalar(psql, host, port, user, dbname, sql):
    stdout, _stderr = run_psql(
        psql, host, port, user, dbname, sql=sql, tuples_only=True
    )
    return stdout.strip()


def _expect_denied(psql, host, port, user, dbname, sql, check, reporter):
    try:
        run_psql(psql, host, port, user, dbname, sql=sql)
    except PsqlError as exc:
        ok, why = is_permission_denied(exc.stdout, exc.stderr)
        if ok:
            reporter.ok(check)
        else:
            reporter.bad(
                check,
                "expected SQLSTATE 42501 / permission denied, got: %s" % why,
            )
        return
    reporter.bad(check, "unexpectedly succeeded")


def _create_probe_objects(psql, host, port, superuser):
    sql = (
        "DROP TABLE IF EXISTS %s;"
        "DROP FUNCTION IF EXISTS %s();"
        "DROP FUNCTION IF EXISTS %s();"
        "CREATE TABLE %s(id int);"
        "INSERT INTO %s(id) VALUES (1);"
        "CREATE FUNCTION %s() RETURNS integer LANGUAGE sql AS $$ SELECT 1 $$;"
        % (
            PROBE_TABLE,
            PROBE_FN,
            PROBE_FN_NEW,
            PROBE_TABLE,
            PROBE_TABLE,
            PROBE_FN,
        )
    )
    run_psql(psql, host, port, superuser, "northwind", sql=sql)


def _apply_grants(psql, host, port, superuser):
    grants = grants_sql_path()
    if not os.path.isfile(grants):
        raise PsqlError(2, "", "missing grants file: %s" % grants)
    run_psql(psql, host, port, superuser, "northwind", sql_file=grants)


def _create_post_grant_function(psql, host, port, superuser):
    sql = (
        "CREATE FUNCTION %s() RETURNS integer LANGUAGE sql AS $$ SELECT 1 $$;"
        % PROBE_FN_NEW
    )
    run_psql(psql, host, port, superuser, "northwind", sql=sql)


def _teardown_probe(psql, host, port, superuser):
    sql = (
        "DROP TABLE IF EXISTS %s;"
        "DROP FUNCTION IF EXISTS %s();"
        "DROP FUNCTION IF EXISTS %s();" % (PROBE_TABLE, PROBE_FN, PROBE_FN_NEW)
    )
    run_psql(psql, host, port, superuser, "northwind", sql=sql)


def _mark_northwind_setup_failed(reporter, reason):
    reporter.bad(NORTHWIND_SETUP_CHECKS[0], "probe/grants setup: %s" % reason)
    for name in NORTHWIND_SETUP_CHECKS[1:]:
        reporter.bad(name, "probe/grants setup failed")


def verify(args, reporter):
    psql = find_psql(args.psql)
    host = args.host
    port = args.port
    superuser = args.superuser

    try:
        version = _scalar(
            psql,
            host,
            port,
            superuser,
            "postgres",
            "SELECT current_setting('server_version_num')",
        )
    except (PsqlError, FileNotFoundError) as exc:
        reporter.bad("server_version_num", str(exc))
        return

    if re.fullmatch(r"16\d{4}", version):
        reporter.ok("server_version_num")
    else:
        reporter.bad(
            "server_version_num",
            "expected 16xxxx, got %r" % version,
        )

    probe_attempted = False
    try:
        try:
            probe_attempted = True
            _create_probe_objects(psql, host, port, superuser)
            _apply_grants(psql, host, port, superuser)
            _create_post_grant_function(psql, host, port, superuser)
        except PsqlError as exc:
            _mark_northwind_setup_failed(reporter, exc)
        else:
            try:
                _scalar(
                    psql,
                    host,
                    port,
                    "northwind_ro",
                    "northwind",
                    "SELECT 1",
                )
                reporter.ok("northwind_ro_select_1")
            except PsqlError as exc:
                reporter.bad("northwind_ro_select_1", str(exc))
            try:
                value = _scalar(
                    psql,
                    host,
                    port,
                    "northwind_ro",
                    "northwind",
                    "SELECT id FROM %s LIMIT 1" % PROBE_TABLE,
                )
                if value == "1":
                    reporter.ok("northwind_ro_select_probe")
                else:
                    reporter.bad(
                        "northwind_ro_select_probe",
                        "expected id=1, got %r" % value,
                    )
            except PsqlError as exc:
                reporter.bad("northwind_ro_select_probe", str(exc))

            _expect_denied(
                psql,
                host,
                port,
                "northwind_ro",
                "northwind",
                "CREATE TEMP TABLE _sqlplus_temp_probe(id int)",
                "northwind_ro_create_temp_denied",
                reporter,
            )
            _expect_denied(
                psql,
                host,
                port,
                "northwind_ro",
                "northwind",
                "INSERT INTO %s(id) VALUES (2)" % PROBE_TABLE,
                "northwind_ro_insert_probe_denied",
                reporter,
            )
            _expect_denied(
                psql,
                host,
                port,
                "northwind_ro",
                "northwind",
                "CREATE TABLE public._sqlplus_ro_create(id int)",
                "northwind_ro_create_table_denied",
                reporter,
            )
            _expect_denied(
                psql,
                host,
                port,
                "northwind_ro",
                "northwind",
                "SELECT %s()" % PROBE_FN,
                "northwind_ro_execute_denied",
                reporter,
            )
            _expect_denied(
                psql,
                host,
                port,
                "northwind_ro",
                "northwind",
                "SELECT %s()" % PROBE_FN_NEW,
                "northwind_ro_execute_new_denied",
                reporter,
            )
    finally:
        if probe_attempted:
            try:
                _teardown_probe(psql, host, port, superuser)
            except PsqlError as exc:
                reporter.bad("probe_cleanup", str(exc))

    try:
        run_psql(
            psql,
            host,
            port,
            "assist_app",
            "assist",
            sql="DROP TABLE IF EXISTS %s" % ASSIST_TABLE,
        )
        run_psql(
            psql,
            host,
            port,
            "assist_app",
            "assist",
            sql="CREATE TABLE %s(id int)" % ASSIST_TABLE,
        )
        reporter.ok("assist_app_create_table")
    except PsqlError as exc:
        reporter.bad("assist_app_create_table", str(exc))
        reporter.bad("assist_app_insert", "CREATE TABLE failed")
        reporter.bad("assist_app_select", "CREATE TABLE failed")
        reporter.bad("assist_app_drop", "CREATE TABLE failed")
    else:
        try:
            run_psql(
                psql,
                host,
                port,
                "assist_app",
                "assist",
                sql="INSERT INTO %s(id) VALUES (1)" % ASSIST_TABLE,
            )
            reporter.ok("assist_app_insert")
        except PsqlError as exc:
            reporter.bad("assist_app_insert", str(exc))
        try:
            value = _scalar(
                psql,
                host,
                port,
                "assist_app",
                "assist",
                "SELECT id FROM %s" % ASSIST_TABLE,
            )
            if value == "1":
                reporter.ok("assist_app_select")
            else:
                reporter.bad("assist_app_select", "expected 1, got %r" % value)
        except PsqlError as exc:
            reporter.bad("assist_app_select", str(exc))
        try:
            run_psql(
                psql,
                host,
                port,
                "assist_app",
                "assist",
                sql="DROP TABLE %s" % ASSIST_TABLE,
            )
            reporter.ok("assist_app_drop")
        except PsqlError as exc:
            reporter.bad("assist_app_drop", str(exc))

    try:
        flags = _scalar(
            psql,
            host,
            port,
            superuser,
            "postgres",
            "SELECT rolsuper::text || '|' || rolcreatedb::text || '|' || "
            "rolcreaterole::text FROM pg_roles WHERE rolname = 'northwind_ro'",
        )
    except PsqlError as exc:
        reporter.bad("northwind_ro_role_flags", str(exc))
        return
    parts = flags.split("|")
    if len(parts) == 3 and all(p.lower() in ("f", "false") for p in parts):
        reporter.ok("northwind_ro_role_flags")
    else:
        reporter.bad(
            "northwind_ro_role_flags",
            "expected rolsuper,rolcreatedb,rolcreaterole all false, got %r" % flags,
        )


def main(argv=None):
    args = parse_args(argv)
    reporter = Reporter()
    try:
        verify(args, reporter)
    except FileNotFoundError as exc:
        reporter.bad("psql", str(exc))
    reporter.summary()
    passed, failed = reporter.counts()
    if failed == 0 and passed > 0:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

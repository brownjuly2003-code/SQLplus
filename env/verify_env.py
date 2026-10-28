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

NW_DATABASES = ("northwind", "northwind_100k", "northwind_1m")
NW_BASE_ORDERS = 830
NW_BASE_ORDER_DETAILS = 2155
NW_CUSTOMERS = 91
NW_PRODUCTS = 77
NW_CATEGORIES = 8
NW_FACTORS = {
    "northwind": 1,
    "northwind_100k": 47,
    "northwind_1m": 465,
}
NW_COUNT_METRICS = (
    "orders",
    "order_details",
    "customers",
    "products",
    "categories",
)
NW_TABLES = (
    "categories",
    "customer_customer_demo",
    "customer_demographics",
    "customers",
    "employee_territories",
    "employees",
    "order_details",
    "orders",
    "products",
    "region",
    "shippers",
    "suppliers",
    "territories",
    "us_states",
)
NW_CHECK_SUFFIXES = (
    "exists",
    "orders",
    "order_details",
    "customers",
    "products",
    "categories",
    "orders_order_id_integer",
    "order_details_order_id_integer",
    "ro_select_all_tables",
    "ro_create_temp_denied",
    "ro_insert_denied",
    "ro_no_write_privileges",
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
    parser.add_argument(
        "--major",
        type=int,
        choices=(16, 17, 18),
        default=16,
        help=(
            "expected major version: 16 is the dev cluster, 17 and 18 the "
            "S13 matrix (env/pg_matrix.py)"
        ),
    )
    parser.add_argument(
        "--northwind",
        action="store_true",
        help=(
            "verify northwind, northwind_100k and northwind_1m "
            "(counts, order_id integer, northwind_ro SELECT/TEMP/INSERT, "
            "catalog write-privilege ban)"
        ),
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


def expected_nw_counts(dbname):
    factor = NW_FACTORS[dbname]
    return {
        "orders": NW_BASE_ORDERS * factor,
        "order_details": NW_BASE_ORDER_DETAILS * factor,
        "customers": NW_CUSTOMERS,
        "products": NW_PRODUCTS,
        "categories": NW_CATEGORIES,
    }


def _sql_literal(value):
    return "'%s'" % str(value).replace("'", "''")


def run_psql(
    psql,
    host,
    port,
    user,
    dbname,
    sql=None,
    sql_file=None,
    tuples_only=False,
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
        psql,
        host,
        port,
        user,
        dbname,
        sql=sql,
        tuples_only=True,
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


def _fail_nw_db(reporter, dbname, reason, start_from=0):
    for suffix in NW_CHECK_SUFFIXES[start_from:]:
        reporter.bad("%s_%s" % (dbname, suffix), reason)


_WRITE_PRIV_SQL = """
SELECT hit FROM (
  SELECT n.nspname || '.' || c.relname || ':' || p.priv AS hit
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('REFERENCES')) AS p(priv)
  WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
    AND n.nspname <> 'pg_catalog'
    AND n.nspname <> 'information_schema'
    AND n.nspname NOT LIKE 'pg_toast%%'
    AND has_any_column_privilege(__ROLE__, c.oid, p.priv)
  UNION ALL
  SELECT n.nspname || '.' || c.relname || ':' || p.priv
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN (VALUES ('DELETE'), ('TRUNCATE'), ('TRIGGER')) AS p(priv)
  WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
    AND n.nspname <> 'pg_catalog'
    AND n.nspname <> 'information_schema'
    AND n.nspname NOT LIKE 'pg_toast%%'
    AND has_table_privilege(__ROLE__, c.oid, p.priv)
  UNION ALL
  SELECT n.nspname || '.' || c.relname || ':' || p.priv
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN (VALUES ('USAGE'), ('UPDATE')) AS p(priv)
  WHERE c.relkind = 'S'
    AND n.nspname <> 'pg_catalog'
    AND n.nspname <> 'information_schema'
    AND n.nspname NOT LIKE 'pg_toast%%'
    AND has_sequence_privilege(__ROLE__, c.oid, p.priv)
  UNION ALL
  SELECT n.nspname || '.:CREATE'
  FROM pg_catalog.pg_namespace n
  WHERE n.nspname <> 'pg_catalog'
    AND n.nspname <> 'information_schema'
    AND n.nspname NOT LIKE 'pg_toast%%'
    AND has_schema_privilege(__ROLE__, n.oid, 'CREATE')
  UNION ALL
  SELECT current_database() || '.:CREATE'
  WHERE has_database_privilege(__ROLE__, current_database(), 'CREATE')
) AS write_priv(hit)
ORDER BY 1
""".replace("%%", "%")


def _write_privileges(psql, host, port, superuser, dbname, role):
    sql = _WRITE_PRIV_SQL.replace("__ROLE__", _sql_literal(role))
    stdout, _stderr = run_psql(
        psql,
        host,
        port,
        superuser,
        dbname,
        sql=sql,
        tuples_only=True,
    )
    hits = []
    for line in (stdout or "").splitlines():
        item = line.strip()
        if item:
            hits.append(item)
    return hits


def _check_ro_no_write_privileges(psql, host, port, superuser, dbname, role, reporter):
    check = "%s_ro_no_write_privileges" % dbname
    try:
        hits = _write_privileges(psql, host, port, superuser, dbname, role)
    except PsqlError as exc:
        reporter.bad(check, str(exc))
        return
    if hits:
        reporter.bad(check, "; ".join(hits))
    else:
        reporter.ok(check)


def _order_id_type(psql, host, port, superuser, dbname, rel):
    sql = (
        "SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) "
        "FROM pg_catalog.pg_attribute a "
        "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = '%s' "
        "AND a.attname = 'order_id' AND NOT a.attisdropped" % rel
    )
    return _scalar(psql, host, port, superuser, dbname, sql)


def _verify_one_northwind(psql, host, port, superuser, dbname, reporter):
    try:
        exists = _scalar(
            psql,
            host,
            port,
            superuser,
            "postgres",
            "SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname = '%s')" % dbname,
        )
    except PsqlError as exc:
        _fail_nw_db(reporter, dbname, str(exc))
        return
    if exists.lower() not in ("t", "true"):
        _fail_nw_db(reporter, dbname, "database does not exist")
        return
    reporter.ok("%s_exists" % dbname)

    expected = expected_nw_counts(dbname)
    try:
        row = _scalar(
            psql,
            host,
            port,
            superuser,
            dbname,
            "SELECT (SELECT COUNT(*) FROM orders)::text"
            " || '|' || (SELECT COUNT(*) FROM order_details)::text"
            " || '|' || (SELECT COUNT(*) FROM customers)::text"
            " || '|' || (SELECT COUNT(*) FROM products)::text"
            " || '|' || (SELECT COUNT(*) FROM categories)::text",
        )
    except PsqlError as exc:
        _fail_nw_db(reporter, dbname, str(exc), start_from=1)
        return
    parts = row.split("|")
    if len(parts) != 5:
        _fail_nw_db(
            reporter,
            dbname,
            "unexpected count row %r" % row,
            start_from=1,
        )
        return
    got = {
        "orders": int(parts[0]),
        "order_details": int(parts[1]),
        "customers": int(parts[2]),
        "products": int(parts[3]),
        "categories": int(parts[4]),
    }
    for metric in NW_COUNT_METRICS:
        check = "%s_%s" % (dbname, metric)
        if got[metric] == expected[metric]:
            reporter.ok(check)
        else:
            reporter.bad(
                check,
                "expected %s, got %s" % (expected[metric], got[metric]),
            )

    for rel, suffix in (
        ("orders", "orders_order_id_integer"),
        ("order_details", "order_details_order_id_integer"),
    ):
        check = "%s_%s" % (dbname, suffix)
        try:
            typ = _order_id_type(psql, host, port, superuser, dbname, rel)
        except PsqlError as exc:
            reporter.bad(check, str(exc))
            continue
        if typ == "integer":
            reporter.ok(check)
        else:
            reporter.bad(check, "expected integer, got %r" % typ)

    select_check = "%s_ro_select_all_tables" % dbname
    try:
        listing = _scalar(
            psql,
            host,
            port,
            superuser,
            dbname,
            "SELECT string_agg(relname, ',' ORDER BY relname) "
            "FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    except PsqlError as exc:
        reporter.bad(select_check, str(exc))
        listing = None
    tables = [t for t in (listing or "").split(",") if t]
    missing = [name for name in NW_TABLES if name not in tables]
    failed = []
    if missing:
        failed.append("missing: %s" % ",".join(missing))
    for table in tables:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            failed.append("%s (unsafe name)" % table)
            continue
        try:
            run_psql(
                psql,
                host,
                port,
                "northwind_ro",
                dbname,
                sql="SELECT 1 FROM public.%s LIMIT 1" % table,
            )
        except PsqlError as exc:
            failed.append("%s: %s" % (table, exc))
    if failed:
        reporter.bad(select_check, "; ".join(failed)[:300])
    else:
        reporter.ok(select_check)

    _expect_denied(
        psql,
        host,
        port,
        "northwind_ro",
        dbname,
        "CREATE TEMP TABLE _sqlplus_temp_probe(id int)",
        "%s_ro_create_temp_denied" % dbname,
        reporter,
    )
    _expect_denied(
        psql,
        host,
        port,
        "northwind_ro",
        dbname,
        "BEGIN; INSERT INTO public.categories (category_id, category_name) "
        "VALUES (32767, 'sqlplus_probe'); ROLLBACK;",
        "%s_ro_insert_denied" % dbname,
        reporter,
    )
    _check_ro_no_write_privileges(
        psql,
        host,
        port,
        superuser,
        dbname,
        "northwind_ro",
        reporter,
    )


def verify_northwind(args, reporter):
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
    except PsqlError as exc:
        reporter.bad("server_version_num", str(exc))
        return

    if re.fullmatch(r"%d\d{4}" % args.major, version):
        reporter.ok("server_version_num")
    else:
        reporter.bad(
            "server_version_num",
            "expected %dxxxx, got %r" % (args.major, version),
        )

    for dbname in NW_DATABASES:
        _verify_one_northwind(psql, host, port, superuser, dbname, reporter)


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

    if re.fullmatch(r"%d\d{4}" % args.major, version):
        reporter.ok("server_version_num")
    else:
        reporter.bad(
            "server_version_num",
            "expected %dxxxx, got %r" % (args.major, version),
        )

    # PostgreSQL 17 renamed pg_database.daticulocale to datlocale.
    modern = version.isdigit() and int(version) >= 170000
    locale_column = "datlocale" if modern else "daticulocale"
    try:
        locale = _scalar(
            psql,
            host,
            port,
            superuser,
            "postgres",
            "SELECT datlocprovider::text || '|' || coalesce(%s, '') "
            "FROM pg_database WHERE datname = 'assist'" % locale_column,
        )
    except PsqlError as exc:
        reporter.bad("assist_icu_locale", str(exc))
    else:
        if locale == "i|und":
            reporter.ok("assist_icu_locale")
        else:
            reporter.bad(
                "assist_icu_locale",
                "assist requires LOCALE_PROVIDER icu ICU_LOCALE 'und'; "
                f"got provider|ICU locale {locale!r} (empty means missing database). "
                "See env/README.md section 'ICU locale for assist'.",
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
        if args.northwind:
            verify_northwind(args, reporter)
        else:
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

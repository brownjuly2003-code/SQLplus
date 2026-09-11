#!/usr/bin/env python3
"""Download the pinned Northwind dump and optionally load it into PostgreSQL 16.

Python 3.9 compatible, stdlib only. Passwords come from libpq pgpass
(%APPDATA%\\postgresql\\pgpass.conf on Windows, ~/.pgpass on macOS).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

PINNED_COMMIT = "cd0ef28d66369fbe177778e604e4be0f153c9e5c"
PINNED_URL = (
    "https://raw.githubusercontent.com/pthom/northwind_psql/%s/northwind.sql"
    % PINNED_COMMIT
)
PINNED_SHA256 = "0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c"
PINNED_SIZE = 349810
ORDER_ID_STRIDE = 100000
DATE_SHIFT_DAYS = 21
DATE_CAP = "2026-06-30"
DUMP_NAME = "northwind.sql"

BASE_COUNTS = {
    "orders": 830,
    "order_details": 2155,
    "customers": 91,
    "products": 77,
    "categories": 8,
}
FACTORS = {
    "northwind": 1,
    "northwind_100k": 47,
    "northwind_1m": 465,
}
NORTHWIND_DATABASES = ("northwind", "northwind_100k", "northwind_1m")
RESERVED_DBS = ("postgres", "template0", "template1", "assist")
_SAFE_DB_RULE = (
    "^[a-z_][a-z0-9_]{0,62}$ (PostgreSQL folds unquoted identifiers "
    "to lower case; 63 = NAMEDATALEN-1; mixed or upper case is rejected, "
    "never folded)"
)

WIN_PSQL = r"C:\Program Files\PostgreSQL\16\bin\psql.exe"
MAC_PSQL = "/Applications/Postgres.app/Contents/Versions/16/bin/psql"
MAC_PSQL_USER = os.path.expanduser(
    "~/Applications/Postgres.app/Contents/Versions/16/bin/psql"
)

_SAFE_DB = re.compile(r"^[a-z_][a-z0-9_]{0,62}\Z")
_OBSOLETE_SET = re.compile(r"^\s*SET\s+default_with_oids\b", re.I)

# Drop FKs that reference orders.order_id, widen both order_id columns to
# integer, recreate the FKs. Catalog-driven so the dump's constraint name
# (fk_order_details_orders) is not the only path.
WIDEN_SQL = """
DO $widen$
DECLARE
  rec record;
  def text;
  defs text[] := ARRAY[]::text[];
BEGIN
  FOR rec IN
    SELECT conrelid::regclass AS tbl, conname, pg_get_constraintdef(oid) AS def
    FROM pg_constraint
    WHERE contype = 'f'
      AND confrelid = 'public.orders'::regclass
  LOOP
    defs := array_append(
      defs,
      format('ALTER TABLE %s ADD CONSTRAINT %I %s', rec.tbl, rec.conname, rec.def)
    );
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', rec.tbl, rec.conname);
  END LOOP;

  IF cardinality(defs) = 0 THEN
    RAISE EXCEPTION 'expected at least one FK referencing public.orders';
  END IF;

  ALTER TABLE public.orders ALTER COLUMN order_id TYPE integer;
  ALTER TABLE public.order_details ALTER COLUMN order_id TYPE integer;

  FOREACH def IN ARRAY defs LOOP
    EXECUTE def;
  END LOOP;
END
$widen$;
""".strip()


class FetchError(Exception):
    pass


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


def log(msg):
    sys.stderr.write("[sqlplus-nw] %s\n" % msg)
    sys.stderr.flush()


def env_dir():
    return os.path.dirname(os.path.abspath(__file__))


def default_data_dir():
    return os.path.join(env_dir(), "data")


def amplify_sql_path():
    return os.path.join(env_dir(), "northwind_amplify.sql")


def grants_sql_path():
    return os.path.join(env_dir(), "pg_grants_northwind.sql")


def expected_counts(dbname):
    factor = FACTORS[dbname]
    return {
        "orders": BASE_COUNTS["orders"] * factor,
        "order_details": BASE_COUNTS["order_details"] * factor,
        "customers": BASE_COUNTS["customers"],
        "products": BASE_COUNTS["products"],
        "categories": BASE_COUNTS["categories"],
    }


def sql_ident(name):
    return '"%s"' % name.replace('"', '""')


def sql_literal(value):
    return "'%s'" % str(value).replace("'", "''")


def pgpass_drop_terminator(line):
    """Remove only a trailing line terminator (\\n, then \\r). Spaces stay."""
    if line.endswith("\n"):
        line = line[:-1]
    if line.endswith("\r"):
        line = line[:-1]
    return line


def split_pgpass_line(line):
    """Split a pgpass line into fields, decoding libpq escapes.

    Matches libpq fe-connect.c passwordFromFile:
    - ':' separates fields unless escaped
    - a backslash escapes the next character (\\: -> :, \\\\ -> \\)
    - the password field ends at the first unescaped ':' (libpq
      ignores the rest of the line)
    - a backslash at the very end of the line is kept literally
    - only the line terminator (\\n, \\r) is removed; spaces and
      tabs stay part of the fields (no .strip() on the line)
    """
    line = pgpass_drop_terminator(line)
    fields = []
    buf = []
    escaped = False
    for ch in line:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == ":":
            if len(fields) >= 4:
                fields.append("".join(buf))
                return fields
            fields.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if escaped:
        buf.append("\\")
    fields.append("".join(buf))
    return fields


def escape_pgpass_field(value):
    return value.replace("\\", "\\\\").replace(":", "\\:")


def validate_dbname(name):
    if not name or not _SAFE_DB.match(name):
        raise FetchError(
            "refusing database name %r: must match %s" % (name, _SAFE_DB_RULE)
        )
    if name in RESERVED_DBS:
        raise FetchError(
            "refusing database name %r: reserved (%s)" % (name, ", ".join(RESERVED_DBS))
        )
    return name


def add_pg_args(parser):
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--superuser", default="postgres")
    parser.add_argument(
        "--psql",
        default=None,
        help="psql binary (otherwise PATH, then known PG16 locations)",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="directory for northwind.sql (default: env/data next to this script)",
    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Download the pinned Northwind dump; optionally load a database."
    )
    add_pg_args(parser)
    parser.add_argument(
        "--load",
        action="store_true",
        help="(re)create --db, load the dump, widen order_id, grants, ANALYZE",
    )
    parser.add_argument("--db", default=None, help="target database name (with --load)")
    args = parser.parse_args(argv)
    if args.load and not args.db:
        parser.error("--load requires --db")
    return args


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


def sha256_file(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_dump(path):
    if not os.path.isfile(path):
        raise FetchError("missing dump: %s" % path)
    digest = sha256_file(path)
    if digest != PINNED_SHA256:
        raise FetchError(
            "SHA-256 mismatch: got %s expected %s" % (digest, PINNED_SHA256)
        )
    return digest


def filter_dump_for_pg16(text):
    out = []
    for line in text.splitlines(True):
        if _OBSOLETE_SET.match(line):
            continue
        out.append(line)
    return "".join(out)


def download_dump(dest_path):
    dir_name = os.path.dirname(dest_path)
    if dir_name and not os.path.isdir(dir_name):
        os.makedirs(dir_name)
    fd, tmp = tempfile.mkstemp(prefix="northwind-", suffix=".sql", dir=dir_name or None)
    tmp_used = tmp
    try:
        req = urllib.request.Request(
            PINNED_URL,
            headers={"User-Agent": "sqlplus-northwind-fetch/s0c"},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=120)
        except urllib.error.URLError as exc:
            raise FetchError("download failed: %s" % exc)
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                os.write(fd, chunk)
        finally:
            resp.close()
        os.close(fd)
        fd = -1
        os.replace(tmp, dest_path)
        tmp_used = None
    except Exception:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_used and os.path.isfile(tmp_used):
            try:
                os.remove(tmp_used)
            except OSError:
                pass
        raise


def ensure_dump(data_dir=None):
    data_dir = data_dir or default_data_dir()
    if not os.path.isdir(data_dir):
        os.makedirs(data_dir)
    dest = os.path.join(data_dir, DUMP_NAME)
    if os.path.isfile(dest):
        digest = sha256_file(dest)
        if digest == PINNED_SHA256:
            log("dump present, SHA-256 ok")
            return dest
        log("dump present but SHA-256 mismatch, re-downloading")
    log("downloading %s" % PINNED_URL)
    download_dump(dest)
    try:
        verify_dump(dest)
    except FetchError:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise
    log("dump ready (%s bytes)" % os.path.getsize(dest))
    return dest


def pgpass_path():
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return os.path.join(appdata, "postgresql", "pgpass.conf")
    return os.path.expanduser("~/.pgpass")


def _pgpass_field_matches(field, wanted):
    return field == "*" or field == wanted


def read_pgpass_password(host, port, user, dbname, path=None):
    """Return the password from the first matching pgpass line (libpq order).

    A line matches when each of host, port, database and user equals the
    wanted value or is exactly '*'. No host aliases and no regrouping.
    """
    path = path or pgpass_path()
    if not path or not os.path.isfile(path):
        return None
    wanted_port = str(port)
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = pgpass_drop_terminator(raw)
            if not line or line.startswith("#"):
                continue
            parts = split_pgpass_line(line)
            if len(parts) != 5:
                continue
            h, po, d, u, password = parts
            if not _pgpass_field_matches(h, host):
                continue
            if not _pgpass_field_matches(po, wanted_port):
                continue
            if not _pgpass_field_matches(d, dbname):
                continue
            if not _pgpass_field_matches(u, user):
                continue
            return password
    return None


def upsert_northwind_ro_pgpass(host, port, dbname, path=None):
    path = path or pgpass_path()
    targets = [host]
    if host in ("localhost", "127.0.0.1"):
        other = "127.0.0.1" if host == "localhost" else "localhost"
        if other not in targets:
            targets.append(other)
    per_host = {}
    for h in targets:
        password = read_pgpass_password(h, port, "northwind_ro", "northwind", path=path)
        if password:
            per_host[h] = password
        else:
            log(
                "no northwind_ro pgpass line for host %s database northwind; "
                "not adding a line for %s" % (h, dbname)
            )
    original = ""
    existing = []
    if path and os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            original = fh.read()
        existing = original.splitlines()
    elif not per_host:
        return
    port_s = str(port)
    replace_hosts = set(per_host)
    kept = []
    for line in existing:
        body = pgpass_drop_terminator(line)
        if not body or body.startswith("#"):
            kept.append(line)
            continue
        parts = split_pgpass_line(body)
        if len(parts) != 5:
            kept.append(line)
            continue
        h, po, d, u, _pw = parts
        if u == "northwind_ro" and po == port_s and d == dbname and h in replace_hosts:
            continue
        kept.append(line)
    have = set(kept)
    for h in targets:
        if h not in per_host:
            continue
        new_line = "%s:%s:%s:northwind_ro:%s" % (
            escape_pgpass_field(h),
            escape_pgpass_field(str(port)),
            escape_pgpass_field(dbname),
            escape_pgpass_field(per_host[h]),
        )
        if new_line not in have:
            kept.append(new_line)
            have.add(new_line)
    new_content = "\n".join(kept)
    if kept:
        new_content += "\n"
    if new_content == original:
        return
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    fd, tmp = tempfile.mkstemp(prefix="pgpass-", suffix=".tmp", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new_content)
        os.replace(tmp, path)
        tmp = None
        if os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        if tmp and os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    log("pgpass upserted for %s (password not printed)" % dbname)


def run_psql(
    psql,
    host,
    port,
    user,
    dbname,
    sql=None,
    sql_file=None,
    tuples_only=False,
    extra_args=None,
    timeout=120,
    password=None,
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
    if extra_args:
        cmd.extend(list(extra_args))
    stdin_data = None
    if sql_file is not None:
        cmd.extend(["-f", sql_file])
    else:
        stdin_data = "\\set VERBOSITY verbose\n%s\n" % (sql or "")
    env = os.environ.copy()
    if password is not None:
        env["PGPASSWORD"] = password
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=env,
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


def recreate_database(psql, host, port, superuser, dbname):
    validate_dbname(dbname)
    ident = sql_ident(dbname)
    literal = sql_literal(dbname)
    sql = (
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = %s AND pid <> pg_backend_pid();"
        "DROP DATABASE IF EXISTS %s WITH (FORCE);"
        "CREATE DATABASE %s ENCODING 'UTF8' LOCALE 'C' TEMPLATE template0;"
        % (literal, ident, ident)
    )
    run_psql(psql, host, port, superuser, "postgres", sql=sql, timeout=120)


def load_dump_file(psql, host, port, superuser, dbname, dump_path):
    verify_dump(dump_path)
    with open(dump_path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    filtered = filter_dump_for_pg16(raw)
    fd, tmp = tempfile.mkstemp(prefix="sqlplus-nw-load-", suffix=".sql")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write(filtered)
            if filtered and not filtered.endswith("\n"):
                out.write("\n")
        fd = -1
        run_psql(
            psql,
            host,
            port,
            superuser,
            dbname,
            sql_file=tmp,
            timeout=600,
        )
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.remove(tmp)
        except OSError:
            pass


def widen_order_id(psql, host, port, superuser, dbname):
    run_psql(psql, host, port, superuser, dbname, sql=WIDEN_SQL, timeout=120)


def apply_grants(psql, host, port, superuser, dbname):
    grants = grants_sql_path()
    if not os.path.isfile(grants):
        raise FetchError("missing grants file: %s" % grants)
    run_psql(psql, host, port, superuser, dbname, sql_file=grants, timeout=120)


def run_analyze(psql, host, port, superuser, dbname):
    run_psql(psql, host, port, superuser, dbname, sql="ANALYZE;", timeout=600)


def run_amplify(psql, host, port, superuser, dbname, factor):
    if not isinstance(factor, int):
        raise FetchError("factor must be an int")
    if factor < 1 or factor > 1000:
        raise FetchError("factor out of range: %s" % factor)
    path = amplify_sql_path()
    if not os.path.isfile(path):
        raise FetchError("missing amplify script: %s" % path)
    stdout, stderr = run_psql(
        psql,
        host,
        port,
        superuser,
        dbname,
        sql_file=path,
        extra_args=["-v", "factor=%s" % factor],
        timeout=1800,
    )
    if stderr:
        for line in stderr.splitlines():
            if line.strip():
                log(line)
    return stdout


def read_counts(psql, host, port, superuser, dbname):
    sql = (
        "SELECT (SELECT COUNT(*) FROM orders)::text"
        " || '|' || (SELECT COUNT(*) FROM order_details)::text"
        " || '|' || (SELECT COUNT(*) FROM customers)::text"
        " || '|' || (SELECT COUNT(*) FROM products)::text"
        " || '|' || (SELECT COUNT(*) FROM categories)::text"
    )
    stdout, _stderr = run_psql(
        psql,
        host,
        port,
        superuser,
        dbname,
        sql=sql,
        tuples_only=True,
        timeout=120,
    )
    parts = stdout.strip().split("|")
    if len(parts) != 5:
        raise FetchError("unexpected count row: %r" % stdout)
    names = ("orders", "order_details", "customers", "products", "categories")
    return {name: int(value) for name, value in zip(names, parts)}


def load_database(psql, host, port, superuser, dbname, dump_path, finish=True):
    validate_dbname(dbname)
    log("recreating database %s" % dbname)
    recreate_database(psql, host, port, superuser, dbname)
    log("loading dump into %s" % dbname)
    load_dump_file(psql, host, port, superuser, dbname, dump_path)
    log("widening order_id to integer on %s" % dbname)
    widen_order_id(psql, host, port, superuser, dbname)
    if finish:
        finish_database(psql, host, port, superuser, dbname)


def finish_database(psql, host, port, superuser, dbname):
    log("applying grants on %s" % dbname)
    apply_grants(psql, host, port, superuser, dbname)
    log("ANALYZE %s" % dbname)
    run_analyze(psql, host, port, superuser, dbname)
    try:
        upsert_northwind_ro_pgpass(host, port, dbname)
    except OSError as exc:
        log("pgpass upsert skipped: %s" % exc)


def format_counts_line(dbname, counts, elapsed_s=None):
    parts = ["%s" % dbname]
    if elapsed_s is not None:
        parts.append("elapsed_s=%.3f" % elapsed_s)
    for key in ("orders", "order_details", "customers", "products", "categories"):
        parts.append("%s=%s" % (key, counts[key]))
    return " ".join(parts)


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.load:
            validate_dbname(args.db)
        dump_path = ensure_dump(args.data_dir)
        if not args.load:
            return 0
        psql = find_psql(args.psql)
        load_database(
            psql,
            args.host,
            args.port,
            args.superuser,
            args.db,
            dump_path,
            finish=True,
        )
        counts = read_counts(psql, args.host, args.port, args.superuser, args.db)
        sys.stdout.write(format_counts_line(args.db, counts) + "\n")
        sys.stdout.flush()
        return 0
    except (FetchError, PsqlError, FileNotFoundError) as exc:
        log("ERROR: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

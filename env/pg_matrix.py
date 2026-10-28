#!/usr/bin/env python3
"""A PostgreSQL 17 or 18 cluster for the S13 executor matrix (ADR-001: 16-18).

Python 3.9 compatible, stdlib only. The cluster lives next to the dev 16 and
never touches it: binaries of a pinned archive (env/README.md, "Матрица
PostgreSQL 17/18"), its own data directory and port, started by pg_ctl as the
current user, no service. Every step is idempotent: pgpass lines, initdb,
start, roles and assist (pg_init.sql), northwind, northwind_100k and
northwind_1m (build_northwind.py), verify_env.py. Passwords are generated
here, reach pgpass before initdb and are never printed.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile

_ENV_DIR = os.path.dirname(os.path.abspath(__file__))
if _ENV_DIR not in sys.path:
    sys.path.insert(0, _ENV_DIR)

import build_northwind  # noqa: E402
import northwind_fetch as nw  # noqa: E402

MAJORS = (17, 18)
# Dev 16 (5432 Windows, 5433 iMac) and the foreign servers of the iMac.
RESERVED_PORTS = (5432, 5433, 55432, 55434)
HOSTS = ("localhost", "127.0.0.1")
# User and the database of its pgpass line, as env/README.md "Пароли".
ACCOUNTS = (
    ("postgres", "*"),
    ("assist_app", "assist"),
    ("northwind_ro", "northwind"),
)
EXE = ".exe" if os.name == "nt" else ""


class MatrixError(Exception):
    pass


def log(msg):
    sys.stderr.write("[sqlplus-pg-matrix] %s\n" % msg)
    sys.stderr.flush()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Create, start and fill a PostgreSQL 17 or 18 cluster for the "
            "S13 executor matrix; --stop stops it."
        )
    )
    parser.add_argument("--major", type=int, choices=MAJORS, required=True)
    parser.add_argument("--bin", required=True, help="bin directory of that major")
    parser.add_argument("--data", required=True, help="data directory of the cluster")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument(
        "--locale",
        default=None,
        help=(
            "initdb locale (default as the dev 16: English_United States.1252 "
            "on Windows, en_US.UTF-8 elsewhere)"
        ),
    )
    parser.add_argument("--stop", action="store_true", help="stop the cluster")
    args = parser.parse_args(argv)
    if args.port in RESERVED_PORTS:
        parser.error("port %d belongs to another server" % args.port)
    if args.locale is None:
        args.locale = "English_United States.1252" if os.name == "nt" else "en_US.UTF-8"
    return args


def tool(bin_dir, name):
    path = os.path.join(bin_dir, name + EXE)
    if not os.path.isfile(path):
        raise MatrixError("%s not found in %s" % (name, bin_dir))
    return path


def binary_major(bin_dir):
    out = subprocess.run(
        [tool(bin_dir, "postgres"), "-V"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    ).stdout
    match = re.search(r"\(PostgreSQL\) (\d+)\.", out)
    if not match:
        raise MatrixError("cannot read the version of %s" % bin_dir)
    return int(match.group(1))


def exact_password(path, host, port, user, dbname):
    """The password of a line for exactly these four fields, no wildcards."""
    if not os.path.isfile(path):
        return None
    wanted = [host, str(port), dbname, user]
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = nw.pgpass_drop_terminator(raw)
            if not line or line.startswith("#"):
                continue
            parts = nw.split_pgpass_line(line)
            if len(parts) == 5 and parts[:4] == wanted:
                return parts[4]
    return None


def _append_lines(path, lines):
    original = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            original = fh.read()
    if original and not original.endswith("\n"):
        original += "\n"
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    fd, tmp = tempfile.mkstemp(prefix="pgpass-", suffix=".tmp", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(original + "".join(line + "\n" for line in lines))
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.isfile(tmp):
            os.remove(tmp)


def ensure_pgpass(path, port, fresh):
    """Lines for every account on both hosts; new passwords only where none.

    Without a superuser line an existing cluster cannot be reached again, so
    that is an error; the other two are reset by pg_init.sql from pgpass.
    """
    added = []
    for user, dbname in ACCOUNTS:
        found = [exact_password(path, host, port, user, dbname) for host in HOSTS]
        if all(found):
            continue
        if user == "postgres" and not fresh:
            raise MatrixError(
                "the cluster exists but pgpass has no postgres line for port %d: "
                "restore the line or remove this cluster's data directory" % port
            )
        password = next((p for p in found if p), None) or secrets.token_urlsafe(24)
        for host, current in zip(HOSTS, found):
            if not current:
                fields = (host, str(port), dbname, user, password)
                added.append(":".join(nw.escape_pgpass_field(f) for f in fields))
    if added:
        _append_lines(path, added)
        log(
            "pgpass: %d line(s) for port %d (passwords not printed)"
            % (len(added), port)
        )
    return len(added)


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def configured_port(data):
    port = None
    with open(os.path.join(data, "postgresql.conf"), "r", encoding="utf-8") as fh:
        for line in fh:
            match = re.match(r"\s*port\s*=\s*(\d+)", line)
            if match:
                port = int(match.group(1))
    return port


def initdb(bin_dir, data, port, locale, password):
    fd, pwfile = tempfile.mkstemp(prefix="sqlplus-pw-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(password + "\n")
        code = subprocess.run(
            [
                tool(bin_dir, "initdb"),
                "-D",
                data,
                "-U",
                "postgres",
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=" + locale,
                "--pwfile=" + pwfile,
            ],
            stdout=subprocess.DEVNULL,
        ).returncode
    finally:
        os.remove(pwfile)
    if code != 0:
        raise MatrixError("initdb failed with exit %d" % code)
    with open(
        os.path.join(data, "postgresql.conf"), "a", encoding="utf-8", newline="\n"
    ) as fh:
        fh.write(
            "\n# SQLplus S13 matrix (env/pg_matrix.py)\n"
            "listen_addresses = 'localhost'\n"
            "port = %d\n"
            "password_encryption = scram-sha-256\n" % port
        )
    log("initdb done in %s" % data)


def is_running(bin_dir, data):
    return (
        subprocess.run(
            [tool(bin_dir, "pg_ctl"), "-D", data, "status"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def start(bin_dir, data, port):
    if is_running(bin_dir, data):
        log("already running")
        return
    if port_in_use(port):
        raise MatrixError("port %d is taken by another server" % port)
    code = subprocess.run(
        [
            tool(bin_dir, "pg_ctl"),
            "-D",
            data,
            "-l",
            os.path.join(data, "server.log"),
            "-w",
            "-t",
            "120",
            "start",
        ],
        stdout=subprocess.DEVNULL,
    ).returncode
    if code != 0:
        raise MatrixError("pg_ctl start failed with exit %d, see server.log" % code)
    log("started on localhost:%d" % port)


def stop(bin_dir, data):
    if not is_running(bin_dir, data):
        log("not running")
        return
    code = subprocess.run(
        [tool(bin_dir, "pg_ctl"), "-D", data, "-m", "fast", "-w", "stop"],
        stdout=subprocess.DEVNULL,
    ).returncode
    if code != 0:
        raise MatrixError("pg_ctl stop failed with exit %d" % code)
    log("stopped")


def init_roles(psql, port, path):
    assist = exact_password(path, "localhost", port, "assist_app", "assist")
    ro = exact_password(path, "localhost", port, "northwind_ro", "northwind")
    # Exit code only: an exception that printed argv would print -v *_pw=.
    code = subprocess.run(
        [
            psql,
            "-X",
            "-q",
            "-w",
            "-h",
            "localhost",
            "-p",
            str(port),
            "-U",
            "postgres",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            "assist_pw=" + assist,
            "-v",
            "ro_pw=" + ro,
            "-f",
            os.path.join(_ENV_DIR, "pg_init.sql"),
        ],
        stdout=subprocess.DEVNULL,
    ).returncode
    if code != 0:
        raise MatrixError("pg_init.sql failed with exit %d" % code)
    log("roles and assist ready")


def northwind(psql, port):
    """Build each northwind database unless its counts are already right."""
    args = argparse.Namespace(host="localhost", port=port, superuser="postgres")
    dump = None
    for dbname in nw.NORTHWIND_DATABASES:
        try:
            counts = nw.read_counts(psql, "localhost", port, "postgres", dbname)
        except (nw.PsqlError, nw.FetchError):
            counts = None
        expected = nw.expected_counts(dbname)
        if counts and all(counts.get(k) == v for k, v in expected.items()):
            nw.upsert_northwind_ro_pgpass("localhost", port, dbname)
            log("%s already built" % dbname)
            continue
        dump = dump or nw.ensure_dump(None)
        build_northwind.build_one(psql, args, dump, dbname, nw.FACTORS[dbname])


def verify(psql, port, major):
    script = os.path.join(_ENV_DIR, "verify_env.py")
    base = [sys.executable, script, "--port", str(port), "--psql", psql]
    base += ["--major", str(major)]
    for extra in ([], ["--northwind"]):
        if subprocess.run(base + extra).returncode != 0:
            raise MatrixError("verify_env.py %s failed" % " ".join(extra))


def main(argv=None):
    args = parse_args(argv)
    bin_dir = os.path.abspath(args.bin)
    data = os.path.abspath(args.data)
    try:
        if args.stop:
            stop(bin_dir, data)
            return 0
        found = binary_major(bin_dir)
        if found != args.major:
            raise MatrixError(
                "%s is PostgreSQL %d, not %d" % (bin_dir, found, args.major)
            )
        fresh = not os.path.isfile(os.path.join(data, "PG_VERSION"))
        if not fresh:
            with open(os.path.join(data, "PG_VERSION"), "r", encoding="utf-8") as fh:
                on_disk = fh.read().strip()
            if on_disk != str(args.major):
                raise MatrixError("%s holds PostgreSQL %s" % (data, on_disk))
            if configured_port(data) != args.port:
                raise MatrixError("%s is configured for another port" % data)
        path = nw.pgpass_path()
        ensure_pgpass(path, args.port, fresh)
        if fresh:
            if port_in_use(args.port):
                raise MatrixError("port %d is taken by another server" % args.port)
            password = exact_password(path, "localhost", args.port, "postgres", "*")
            initdb(bin_dir, data, args.port, args.locale, password)
        start(bin_dir, data, args.port)
        psql = tool(bin_dir, "psql")
        init_roles(psql, args.port, path)
        northwind(psql, args.port)
        verify(psql, args.port, args.major)
        log("PostgreSQL %d ready on localhost:%d" % (args.major, args.port))
        return 0
    except (MatrixError, nw.FetchError, nw.PsqlError, OSError) as exc:
        log("ERROR: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

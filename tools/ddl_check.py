"""Execute the PostgreSQL DDL contract embedded in a Markdown document."""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5432
DEFAULT_SUPERUSER = "postgres"
WIN_PSQL = r"C:\Program Files\PostgreSQL\16\bin\psql.exe"
MAC_PSQL = "/Applications/Postgres.app/Contents/Versions/16/bin/psql"
MAC_PSQL_USER = os.path.expanduser(
    "~/Applications/Postgres.app/Contents/Versions/16/bin/psql"
)
FENCE_OPEN_RE = re.compile(
    r"^(?P<indent> {0,3})(?P<marker>`{3,}|~{3,})(?P<info>[^\r\n]*)$"
)
DATABASE_RE = re.compile(r"^ddl_check_[0-9a-f]{16}$")
EXPECT_RE = re.compile(
    r"\A[ \t]*--[ \t]*expect:[ \t]*(?P<value>\S(?:[^\r\n]*\S)?)[ \t]*(?:\r?\n|\Z)",
    re.IGNORECASE,
)
REJECT_RE = re.compile(
    r"^[ \t]*--[ \t]*reject:[ \t]*(?:\r?\n|\Z)",
    re.IGNORECASE | re.MULTILINE,
)
SQLSTATE_RE = re.compile(r"^[0-9A-Z]{5}$", re.IGNORECASE)
ERROR_SQLSTATE_RE = re.compile(
    r"^ERROR:\s*(?P<value>[0-9A-Z]{5}):",
    re.IGNORECASE | re.MULTILINE,
)
PRIMARY_DIAGNOSTIC_RE = re.compile(
    r"^(?:ERROR|FATAL|PANIC|WARNING|NOTICE|INFO|LOG|DEBUG):",
    re.IGNORECASE | re.MULTILINE,
)
CONSTRAINT_NAME_RE = re.compile(
    r"^CONSTRAINT NAME:\s*(?P<value>\S(?:[^\r\n]*\S)?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


class Reporter:
    """Print and retain bounded PASS/FAIL evidence."""

    def __init__(self) -> None:
        self._rows: list[tuple[bool, str, str | None]] = []

    def ok(self, name: str) -> None:
        self._rows.append((True, name, None))
        print(f"PASS {name}")
        sys.stdout.flush()

    def bad(self, name: str, reason: str) -> None:
        reason = one_line(reason)
        self._rows.append((False, name, reason))
        print(f"FAIL {name}: {reason}")
        sys.stdout.flush()

    def counts(self) -> tuple[int, int]:
        passed = sum(1 for ok, _, _ in self._rows if ok)
        failed = sum(1 for ok, _, _ in self._rows if not ok)
        return passed, failed

    def summary(self) -> bool:
        passed, failed = self.counts()
        print(f"SUMMARY: {passed} passed, {failed} failed")
        sys.stdout.flush()
        return passed > 0 and failed == 0


class PsqlError(Exception):
    """A bounded representation of a failed psql process."""

    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        message = one_line(f"{stderr or ''}\n{stdout or ''}")
        super().__init__(message or f"psql exit {returncode}")


def one_line(text: str) -> str:
    compact = re.sub(r"\s+", " ", (text or "").strip())
    if len(compact) > 400:
        return compact[:397] + "..."
    return compact


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Apply Markdown ```sql blocks to an isolated PostgreSQL 16 database "
            "and require every ```sql-test block to fail."
        )
    )
    parser.add_argument("document", type=Path)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--superuser", default=DEFAULT_SUPERUSER)
    parser.add_argument(
        "--psql",
        default=None,
        help="psql binary (otherwise PATH, then known PostgreSQL 16 locations)",
    )
    return parser.parse_args(argv)


def find_psql(explicit: str | None = None) -> str:
    if explicit:
        if not os.path.isfile(explicit):
            raise FileNotFoundError(f"psql not found: {explicit}")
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


def _opening_fence(line: str) -> tuple[str, int, str] | None:
    match = FENCE_OPEN_RE.fullmatch(line)
    if match is None:
        return None
    marker = match.group("marker")
    info = match.group("info").strip()
    if marker[0] == "`" and "`" in info:
        return None
    language = info.split(None, 1)[0].lower() if info else ""
    return marker[0], len(marker), language


def _is_closing_fence(line: str, marker: str, minimum_length: int) -> bool:
    indent = len(line) - len(line.lstrip(" "))
    if indent > 3:
        return False
    body = line[indent:]
    marker_length = len(body) - len(body.lstrip(marker))
    return marker_length >= minimum_length and body[marker_length:].strip(" \t") == ""


def extract_sql_blocks(markdown: str) -> tuple[list[str], list[str]]:
    """Return executable DDL and expected-failure blocks in document order."""
    ddl_blocks: list[str] = []
    test_blocks: list[str] = []
    active_language: str | None = None
    active_marker = ""
    active_marker_length = 0
    active_lines: list[str] = []

    for line in markdown.splitlines(keepends=True):
        fence_line = line.rstrip("\r\n")
        if active_language is None:
            opening = _opening_fence(fence_line)
            if opening is not None:
                active_marker, active_marker_length, active_language = opening
                active_lines = []
            continue
        if _is_closing_fence(
            fence_line,
            active_marker,
            active_marker_length,
        ):
            block = "".join(active_lines)
            if active_language == "sql":
                ddl_blocks.append(block)
            elif active_language == "sql-test":
                test_blocks.append(block)
            active_language = None
            active_marker = ""
            active_marker_length = 0
            active_lines = []
            continue
        active_lines.append(line)

    if active_language is not None:
        raise ValueError(f"unclosed fenced block: {active_language or '(plain)'}")
    return ddl_blocks, test_blocks


def split_sql_test(block: str) -> tuple[str, str, str]:
    """Return the expected error, successful fixture, and rejected statement."""
    expectation = EXPECT_RE.match(block)
    if expectation is None:
        raise ValueError("first line must be '-- expect: <SQLSTATE-or-constraint>'")
    expected = expectation.group("value").strip()
    body = block[expectation.end() :]
    reject_markers = list(REJECT_RE.finditer(body))
    if len(reject_markers) != 1:
        raise ValueError("exactly one '-- reject:' marker is required")
    marker = reject_markers[0]
    fixture = body[: marker.start()].strip()
    rejected = body[marker.end() :].strip()
    if not rejected:
        raise ValueError("the rejected statement after '-- reject:' is empty")
    return expected, fixture, rejected


def matches_expected_error(expected: str, stderr: str, _stdout: str) -> bool:
    """Match an expected SQLSTATE or constraint against verbose psql fields."""
    error_records = list(ERROR_SQLSTATE_RE.finditer(stderr))
    if not error_records:
        return False
    final_error = error_records[-1]
    if SQLSTATE_RE.fullmatch(expected):
        return final_error.group("value").upper() == expected.upper()
    next_record = PRIMARY_DIAGNOSTIC_RE.search(stderr, final_error.end())
    record_end = next_record.start() if next_record is not None else len(stderr)
    error_record = stderr[final_error.start() : record_end]
    return any(
        match.group("value") == expected
        for match in CONSTRAINT_NAME_RE.finditer(error_record)
    )


def transaction_sql(*parts: str) -> str:
    statements = [part.rstrip() for part in parts if part.strip()]
    body = "\n".join(statements)
    return f"BEGIN;\n{body}\nROLLBACK;"


def new_database_name() -> str:
    return "ddl_check_" + secrets.token_hex(8)


def quoted_database(name: str) -> str:
    if not DATABASE_RE.fullmatch(name):
        raise ValueError(f"unsafe temporary database name: {name!r}")
    return f'"{name}"'


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def run_psql(
    psql: str,
    host: str,
    port: int,
    user: str,
    dbname: str,
    sql: str,
    timeout: int = 120,
) -> str:
    command = [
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
        "-t",
        "-A",
    ]
    try:
        process = subprocess.run(
            command,
            input=f"\\set VERBOSITY verbose\n{sql.rstrip()}\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise PsqlError(127, "", str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or "psql timed out"
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        raise PsqlError(124, stdout, stderr) from exc
    if process.returncode != 0:
        raise PsqlError(process.returncode, process.stdout, process.stderr)
    return process.stdout


def _drop_database(
    args: argparse.Namespace,
    psql: str,
    database_name: str,
    reporter: Reporter,
) -> bool:
    database = quoted_database(database_name)
    literal = sql_literal(database_name)
    cleanup_sql = f"""
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = {literal}
  AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS {database};
"""
    try:
        run_psql(
            psql,
            args.host,
            args.port,
            args.superuser,
            "postgres",
            cleanup_sql,
        )
    except PsqlError as exc:
        reporter.bad("drop_database", str(exc))
        return False
    reporter.ok("drop_database")
    return True


def check_document(args: argparse.Namespace, reporter: Reporter) -> bool:
    try:
        markdown = args.document.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        reporter.bad("read_document", str(exc))
        return False

    try:
        ddl_blocks, test_blocks = extract_sql_blocks(markdown)
    except ValueError as exc:
        reporter.bad("markdown_fences", str(exc))
        return False
    if not ddl_blocks:
        reporter.bad("ddl_blocks", "no executable ```sql blocks")
        return False
    reporter.ok(f"markdown_blocks_{len(ddl_blocks)}_ddl_{len(test_blocks)}_negative")

    parsed_tests: list[tuple[str, str, str]] = []
    for number, block in enumerate(test_blocks, start=1):
        try:
            parsed_tests.append(split_sql_test(block))
        except ValueError as exc:
            reporter.bad(f"sql_test_{number:02d}_contract", str(exc))
            return False

    try:
        psql = find_psql(args.psql)
    except FileNotFoundError as exc:
        reporter.bad("psql", str(exc))
        return False

    database_name = new_database_name()
    database = quoted_database(database_name)
    database_literal = sql_literal(database_name)
    create_attempted = False
    result = True
    try:
        try:
            version_text = run_psql(
                psql,
                args.host,
                args.port,
                args.superuser,
                "postgres",
                "SELECT current_setting('server_version_num');",
            ).strip()
            version_number = int(version_text)
        except (PsqlError, ValueError) as exc:
            reporter.bad("postgres_16", str(exc))
            return False
        if not 160000 <= version_number < 170000:
            reporter.bad("postgres_16", f"server_version_num={version_number}")
            return False
        reporter.ok("postgres_16")

        try:
            name_collision = run_psql(
                psql,
                args.host,
                args.port,
                args.superuser,
                "postgres",
                (f"SELECT 1 FROM pg_database WHERE datname = {database_literal};"),
            ).strip()
        except PsqlError as exc:
            reporter.bad("database_name_available", str(exc))
            return False
        if name_collision:
            reporter.bad(
                "database_name_available",
                f"temporary database already exists: {database_name}",
            )
            return False
        reporter.ok("database_name_available")

        create_attempted = True
        try:
            run_psql(
                psql,
                args.host,
                args.port,
                args.superuser,
                "postgres",
                f"CREATE DATABASE {database} TEMPLATE template0 ENCODING 'UTF8';",
            )
            reporter.ok("create_database")
        except PsqlError as exc:
            reporter.bad("create_database", str(exc))
            return False

        for number, block in enumerate(ddl_blocks, start=1):
            try:
                run_psql(
                    psql,
                    args.host,
                    args.port,
                    args.superuser,
                    database_name,
                    block,
                )
            except PsqlError as exc:
                reporter.bad(f"ddl_block_{number:02d}", str(exc))
                result = False
                break
            reporter.ok(f"ddl_block_{number:02d}")

        if result:
            for number, (expected, fixture, rejected) in enumerate(
                parsed_tests,
                start=1,
            ):
                try:
                    run_psql(
                        psql,
                        args.host,
                        args.port,
                        args.superuser,
                        database_name,
                        transaction_sql(fixture),
                    )
                except PsqlError as exc:
                    reporter.bad(f"sql_test_{number:02d}_fixture", str(exc))
                    result = False
                    continue
                reporter.ok(f"sql_test_{number:02d}_fixture")

                try:
                    run_psql(
                        psql,
                        args.host,
                        args.port,
                        args.superuser,
                        database_name,
                        transaction_sql(fixture, rejected),
                    )
                except PsqlError as exc:
                    if exc.returncode != 3:
                        reporter.bad(
                            f"sql_test_{number:02d}_rejected",
                            f"psql exit {exc.returncode}, expected script error exit 3",
                        )
                        result = False
                        continue
                    if not matches_expected_error(
                        expected,
                        exc.stderr,
                        exc.stdout,
                    ):
                        reporter.bad(
                            f"sql_test_{number:02d}_rejected",
                            f"expected SQLSTATE or constraint {expected!r} not found: {exc}",
                        )
                        result = False
                        continue
                    reporter.ok(f"sql_test_{number:02d}_rejected_{expected}")
                    continue
                reporter.bad(
                    f"sql_test_{number:02d}_rejected",
                    "expected SQL error, block succeeded",
                )
                result = False
    finally:
        if create_attempted and not _drop_database(
            args,
            psql,
            database_name,
            reporter,
        ):
            result = False
    return result


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    reporter = Reporter()
    try:
        result = check_document(args, reporter)
    except KeyboardInterrupt:
        reporter.bad("interrupted", "Ctrl+C")
        reporter.summary()
        return 130
    summary_ok = reporter.summary()
    return 0 if result and summary_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

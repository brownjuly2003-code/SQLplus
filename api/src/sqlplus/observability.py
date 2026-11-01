"""Run metrics and the alerts of ARCHITECTURE §10 for the deployment timer.

`sqlplus maintenance metrics` and `sqlplus maintenance alerts` read the run
journal out of process: a timer runs them, so an alert fires while the api
process is down too, and the exit status is the signal (docs/OPS.md). Only
ids, closed enums, counts and timestamps leave this module: never a
parameter, SQL text, user, connection name, budget or secret.

Each window is bounded and computed once from the clock of `assist`, then
passed as parameters, as in the reaper and purge (DATA_MODEL Retention):
terminal runs are the range Index Cond of run_retention_idx, running runs an
index on `status = 'running'` (run_reaper_idx or run_status_started_idx),
so no query reads the history outside a window, and each read has a
statement timeout and, in `metrics`, a lock timeout: a lock on `run` ends
the command instead of holding it.
A queue rejection is a `failed/queue_timeout` row (EXEC_PIPELINE §7.1, §11).
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import socket
import ssl
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg

from sqlplus.clock import rfc3339
from sqlplus.db import (
    ASSIST_OK,
    ASSIST_UNAVAILABLE,
    MIGRATIONS_MISSING,
    MIGRATIONS_OK,
    MIGRATIONS_UNKNOWN,
    classify_revisions,
)
from sqlplus.execution import runs

# The widest metrics window: one query never spans more than a day.
MAX_WINDOW_MINUTES = 1440
# A day of the journal through an index answers well inside this. It stops
# a plan gone slow, and with it the ACCESS SHARE lock on `run` that a
# waiting DDL would queue every api statement behind.
METRICS_STATEMENT_TIMEOUT_MS = 30_000
# ARCHITECTURE §10: the share of `timeout` above 10 % over 15 minutes.
ALERT_WINDOW = timedelta(minutes=15)
TIMEOUT_SHARE_PERCENT = 10
ALERTS = ("assist_unavailable", "queue_timeout", "timeout_share")
STATE_OK = "ok"
STATE_FIRING = "firing"
STATE_UNKNOWN = "unknown"
API_OK = "ok"
API_NOT_READY = "not_ready"
API_UNAVAILABLE = "unavailable"
JOURNAL_OK = "ok"
# The window read failed: a lock on `run` or the statement timeout.
JOURNAL_UNAVAILABLE = "unavailable"
# Not read: assist is unavailable or off the application head.
JOURNAL_UNKNOWN = "unknown"
READY_PATH = "/health/ready"
# The only 200 body of a ready api (docs/API.md «Health»).
READY_BODY = {"status": "ready", "checks": {"assist": "ok", "migrations": "ok"}}
# /health/ready answers within the ready timeout; the probe waits this longer.
API_MARGIN_S = 2.0
MAX_READY_BODY = 4096

# Byte order, not the ICU collation of assist: the same lines on any cluster.
FINISHED_SQL = """
SELECT connection_id, kind, status, error_class, count(*)
FROM run
WHERE status <> 'running'
  AND finished_at >= %s::timestamptz
  AND finished_at < %s::timestamptz
GROUP BY connection_id, kind, status, error_class
ORDER BY connection_id, kind COLLATE "C", status COLLATE "C",
    error_class COLLATE "C"
"""

RUNNING_SQL = """
SELECT connection_id, kind, count(*),
    count(*) FILTER (WHERE deadline_at < %s::timestamptz)
FROM run
WHERE status = 'running'
GROUP BY connection_id, kind
ORDER BY connection_id, kind COLLATE "C"
"""

_ORIGIN_RE = re.compile(
    r"(https?)://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::([1-9][0-9]{0,4}))?"
)


@dataclass(frozen=True)
class FinishedCount:
    connection_id: int | None
    kind: str
    status: str
    error_class: str | None
    count: int


@dataclass(frozen=True)
class RunningCount:
    connection_id: int | None
    kind: str
    count: int
    # Past deadline_at plus the reaper grace: the next reap aborts them.
    overdue: int


@dataclass(frozen=True)
class ApiOrigin:
    scheme: str
    host: str
    port: int


def parse_api_origin(value: str) -> ApiOrigin:
    """An http(s) origin without userinfo, path, query or fragment."""
    match = _ORIGIN_RE.fullmatch(value)
    if match is None:
        raise ValueError("not an http origin")
    scheme, host, port = match.groups()
    number = int(port) if port is not None else 443 if scheme == "https" else 80
    if number > 65535:
        raise ValueError("not an http origin")
    if host.startswith("["):
        host = host[1:-1]
    return ApiOrigin(scheme, host, number)


def database_now(conn: psycopg.Connection) -> datetime:
    """The clock of assist in UTC.

    psycopg returns timestamptz in the session TimeZone, and arithmetic on
    that wall clock is off across a DST change: a day back is 23 or 25 hours.
    """
    row = conn.execute("SELECT clock_timestamp()").fetchone()
    if row is None or not isinstance(row[0], datetime):
        raise RuntimeError("assist returned no clock")
    return row[0].astimezone(timezone.utc)


def _milliseconds(seconds: float) -> str:
    """A PostgreSQL timeout setting: whole milliseconds, at least one."""
    return str(max(1, int(seconds * 1000)))


def finished_counts(
    conn: psycopg.Connection, start: datetime, end: datetime
) -> list[FinishedCount]:
    """Terminal runs with `start <= finished_at < end`, one row per group."""
    rows = conn.execute(FINISHED_SQL, (start, end)).fetchall()
    return [
        FinishedCount(
            connection_id=None if row[0] is None else int(row[0]),
            kind=str(row[1]),
            status=str(row[2]),
            error_class=None if row[3] is None else str(row[3]),
            count=int(row[4]),
        )
        for row in rows
    ]


def running_counts(
    conn: psycopg.Connection, overdue_before: datetime
) -> list[RunningCount]:
    rows = conn.execute(RUNNING_SQL, (overdue_before,)).fetchall()
    return [
        RunningCount(
            connection_id=None if row[0] is None else int(row[0]),
            kind=str(row[1]),
            count=int(row[2]),
            overdue=int(row[3]),
        )
        for row in rows
    ]


def _wire_id(value: int | None) -> str | None:
    # Ids are decimal strings, as in the API (docs/API.md «Identifiers»).
    return None if value is None else str(value)


def metrics(
    conn: psycopg.Connection, window: timedelta, *, lock_timeout_s: float
) -> list[dict[str, object]]:
    """One snapshot: the window line, then finished groups, then running ones.

    The caller passes a fresh connection: the transaction is REPEATABLE READ
    READ ONLY, so the totals of the window line are the sums of the others.
    Its own timeouts bound every read: a lock held past `lock_timeout_s`
    raises LockNotAvailable, a statement past METRICS_STATEMENT_TIMEOUT_MS
    QueryCanceled.
    """
    conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    conn.read_only = True
    with conn.transaction():
        conn.execute(
            "SELECT set_config('lock_timeout', %s, true),"
            " set_config('statement_timeout', %s, true)",
            (_milliseconds(lock_timeout_s), str(METRICS_STATEMENT_TIMEOUT_MS)),
        )
        end = database_now(conn)
        start = end - window
        finished = finished_counts(conn, start, end)
        # The reaper's own cutoff: overdue is what the next reap aborts.
        running = running_counts(conn, end - runs.REAPER_GRACE)
    span = {"from": rfc3339(start), "to": rfc3339(end)}
    lines: list[dict[str, object]] = [
        {
            "metric": "window",
            "window_minutes": window // timedelta(minutes=1),
            **span,
            "finished": sum(row.count for row in finished),
            "running": sum(row.count for row in running),
            "overdue": sum(row.overdue for row in running),
        }
    ]
    lines += [
        {
            "metric": "finished",
            **span,
            "connection_id": _wire_id(row.connection_id),
            "kind": row.kind,
            "status": row.status,
            "error_class": row.error_class,
            "count": row.count,
        }
        for row in finished
    ]
    lines += [
        {
            "metric": "running",
            "at": span["to"],
            "connection_id": _wire_id(row.connection_id),
            "kind": row.kind,
            "count": row.count,
            "overdue": row.overdue,
        }
        for row in running
    ]
    return lines


class _Deadline:
    """The sockets of one probe, shut down together when its time is up.

    Shut down, never closed here: the worker closes its own sockets, so no
    descriptor number is reused under it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._passed = False

    def track(self, sock: socket.socket) -> None:
        with self._lock:
            if self._passed:
                raise TimeoutError("the probe deadline has passed")
            self._sockets.append(sock)

    def expire(self) -> None:
        with self._lock:
            self._passed = True
            for sock in self._sockets:
                # The base method: SSLSocket.shutdown would also drop the
                # TLS object the worker reads through.
                with contextlib.suppress(OSError):
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)

    def connect(self, host: str, port: int, timeout_s: float | None) -> socket.socket:
        """socket.create_connection, each socket tracked before its connect."""
        error = OSError("no address")
        for family, kind, proto, _name, address in socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        ):
            sock = socket.socket(family, kind, proto)
            try:
                self.track(sock)
                sock.settimeout(timeout_s)
                sock.connect(address)
            except OSError as exc:
                sock.close()
                error = exc
                continue
            return sock
        raise error


class _ProbeHTTPConnection(http.client.HTTPConnection):
    def __init__(self, origin: ApiOrigin, timeout_s: float, deadline: _Deadline):
        super().__init__(origin.host, origin.port, timeout=timeout_s)
        self._deadline = deadline

    def connect(self) -> None:
        self.sock = self._deadline.connect(self.host, self.port, self.timeout)


class _ProbeHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, origin: ApiOrigin, timeout_s: float, deadline: _Deadline):
        self._tls = ssl.create_default_context()
        super().__init__(origin.host, origin.port, timeout=timeout_s, context=self._tls)
        self._deadline = deadline

    def connect(self) -> None:
        sock = self._deadline.connect(self.host, self.port, self.timeout)
        # The handshake reads as well: the TLS socket is tracked before it.
        tls = self._tls.wrap_socket(
            sock, server_hostname=self.host, do_handshake_on_connect=False
        )
        self.sock = tls
        self._deadline.track(tls)
        tls.do_handshake()


def probe_api(origin: ApiOrigin, timeout_s: float) -> str:
    """GET /health/ready of the api process; its body is never printed.

    http.client, not urllib: no proxy from the environment, no redirect.
    One deadline covers the connect, the TLS handshake, the headers and the
    body: socket timeouts alone let a peer that trickles bytes hold the
    probe without end. When it passes, the connection is shut down and the
    daemon worker is left to close it.
    """
    deadline = _Deadline()
    result: list[str] = []

    def work() -> None:
        try:
            result.append(_get_ready(origin, timeout_s, deadline))
        except Exception:
            # A thread's traceback would reach stderr; the api did not answer.
            result.append(API_UNAVAILABLE)

    worker = threading.Thread(target=work, name="sqlplus-api-probe", daemon=True)
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        deadline.expire()
        return API_UNAVAILABLE
    return result[0] if result else API_UNAVAILABLE


def _get_ready(origin: ApiOrigin, timeout_s: float, deadline: _Deadline) -> str:
    connection: http.client.HTTPConnection
    if origin.scheme == "https":
        connection = _ProbeHTTPSConnection(origin, timeout_s, deadline)
    else:
        connection = _ProbeHTTPConnection(origin, timeout_s, deadline)
    try:
        connection.request("GET", READY_PATH, headers={"Accept": "application/json"})
        response = connection.getresponse()
        body = response.read(MAX_READY_BODY + 1)
    except (OSError, http.client.HTTPException):
        return API_UNAVAILABLE
    finally:
        connection.close()
    if response.status != 200 or len(body) > MAX_READY_BODY:
        return API_NOT_READY
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return API_NOT_READY
    return API_OK if document == READY_BODY else API_NOT_READY


def probe_assist(
    conn: psycopg.Connection, head: str, timeout_s: float
) -> tuple[str, str]:
    """`probe_ready` (db.py) over the CLI's own autocommit connection."""
    try:
        conn.execute(
            "SELECT set_config('statement_timeout', %s, false)",
            (_milliseconds(timeout_s),),
        )
        rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
    except psycopg.errors.UndefinedTable:
        return ASSIST_OK, MIGRATIONS_MISSING
    except psycopg.Error:
        return ASSIST_UNAVAILABLE, MIGRATIONS_UNKNOWN
    return ASSIST_OK, classify_revisions(list(rows), head)


def _alert_window(
    conn: psycopg.Connection,
) -> tuple[datetime, datetime, list[FinishedCount]] | None:
    try:
        end = database_now(conn)
        start = end - ALERT_WINDOW
        return start, end, finished_counts(conn, start, end)
    except psycopg.Error:
        return None


def evaluate_alerts(
    conninfo: str, *, head: str, origin: ApiOrigin, timeout_s: float
) -> list[dict[str, object]]:
    """One line per alert of §10, in ALERTS order; state ok, firing or unknown.

    `assist_unavailable` fires unless the api answers ready and the CLI's own
    probe finds assist reachable at the application head with its journal
    readable: a stopped api process fires it as well as a lost database or
    a lock on `run`. The run alerts are unknown when the journal is not read
    at the head, and `checks.journal` says whether it was tried. The session
    statement timeout of probe_assist bounds every read, lock waits included.
    """
    api = probe_api(origin, timeout_s + API_MARGIN_S)
    assist, migrations = ASSIST_UNAVAILABLE, MIGRATIONS_UNKNOWN
    journal = JOURNAL_UNKNOWN
    window = None
    try:
        conn = psycopg.connect(conninfo, autocommit=True)
    except psycopg.OperationalError:
        conn = None
    if conn is not None:
        with conn:
            assist, migrations = probe_assist(conn, head, timeout_s)
            if (assist, migrations) == (ASSIST_OK, MIGRATIONS_OK):
                window = _alert_window(conn)
                journal = JOURNAL_UNAVAILABLE if window is None else JOURNAL_OK
    checks = {
        "api": api,
        "assist": assist,
        "migrations": migrations,
        "journal": journal,
    }
    healthy = all(state == "ok" for state in checks.values())
    lines: list[dict[str, object]] = [
        {
            "alert": "assist_unavailable",
            "state": STATE_OK if healthy else STATE_FIRING,
            "checks": checks,
        }
    ]
    if window is None:
        unknown = {"state": STATE_UNKNOWN, "from": None, "to": None}
        lines.append({"alert": "queue_timeout", **unknown, "count": None})
        lines.append(
            {
                "alert": "timeout_share",
                **unknown,
                "timeouts": None,
                "runs": None,
                "threshold_percent": TIMEOUT_SHARE_PERCENT,
            }
        )
        return lines
    start, end, finished = window
    span = {"from": rfc3339(start), "to": rfc3339(end)}
    queued = sum(row.count for row in finished if row.error_class == "queue_timeout")
    timeouts = sum(row.count for row in finished if row.error_class == "timeout")
    terminal = sum(row.count for row in finished)
    lines.append(
        {
            "alert": "queue_timeout",
            "state": STATE_FIRING if queued > 0 else STATE_OK,
            **span,
            "count": queued,
        }
    )
    lines.append(
        {
            "alert": "timeout_share",
            # Integers only: 1 of 10 is exactly 10 %, not above it.
            "state": STATE_FIRING
            if timeouts * 100 > terminal * TIMEOUT_SHARE_PERCENT
            else STATE_OK,
            **span,
            "timeouts": timeouts,
            "runs": terminal,
            "threshold_percent": TIMEOUT_SHARE_PERCENT,
        }
    )
    return lines

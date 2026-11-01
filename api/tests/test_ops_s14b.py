"""S14b1: run metrics and alerts for the deployment timer (ARCHITECTURE §10).

`sqlplus maintenance metrics` aggregates the run journal over a bounded
window; `sqlplus maintenance alerts` evaluates the three alerts of §10 out of
process, so `assist_unavailable` fires while the api process is down too,
and exits 1 when an alert is not ok (the notifier of the timer unit). A
queue rejection is a `failed/queue_timeout` row (EXEC_PIPELINE §7.1, §11), so
the queue alert reads the journal. Only ids, closed enums, counts and
timestamps leave the commands. `/health/ready` already probes the assist pool
and the migrations (test_health_ready); here also an exhausted pool.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import http.client
import json
import os
import secrets
import select
import socket
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep
from typing import cast
from zoneinfo import ZoneInfo

import psutil
import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
import test_auth_session as base
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.types.json import Jsonb
from test_admin_runs_s10 import add_run
from tlsutil import issue

from sqlplus import cli
from sqlplus.app import create_app
from sqlplus.clock import utc_now

windows_selector = base.windows_selector
db_url = base.db_url
run_cli = s2b3.run_cli

ALERTS = ["assist_unavailable", "queue_timeout", "timeout_share"]
READY = {"status": "ready", "checks": {"assist": "ok", "migrations": "ok"}}
NOT_READY = {
    "error_class": "service_unavailable",
    "message": "Сервис временно недоступен",
    "details": {
        "message_key": "health.not_ready",
        "checks": {"assist": "unavailable", "migrations": "unknown"},
    },
    "trace_id": "00000000-0000-4000-8000-000000000000",
}
SQL_SENTINEL = "ops-sql-sentinel"
NAMES = ("ops-connection-sentinel-a", "ops-connection-sentinel-b")
LOGIN = "ops.login.sentinel"
# What the seed and add_run put into the journal; none of it is printed.
JOURNAL_SENTINELS = (
    SQL_SENTINEL,
    *NAMES,
    LOGIN,
    "journal-budget-secret",
    "private-sentinel",
    "a" * 64,
    "b" * 64,
)
WINDOW_KEYS = {
    "metric",
    "window_minutes",
    "from",
    "to",
    "finished",
    "running",
    "overdue",
}
FINISHED_KEYS = {
    "metric",
    "from",
    "to",
    "connection_id",
    "kind",
    "status",
    "error_class",
    "count",
}
RUNNING_KEYS = {"metric", "at", "connection_id", "kind", "count", "overdue"}
MINUTE = timedelta(minutes=1)
NEW_YORK = ZoneInfo("America/New_York")
MAINTENANCE = ["reap", "purge", "metrics", "alerts"]
METRICS_TIMED_OUT = "sqlplus: maintenance metrics: the run journal read timed out\n"


def _connection(url: str, name: str) -> int:
    rows = base.fetch(
        url,
        "INSERT INTO connection (name, host, port, dbname, username,"
        " secret_provider, secret_payload, max_concurrency)"
        " VALUES (%s, 'target.example.test', 5432, 'northwind', 'northwind_ro',"
        " 'env', %s, 1) RETURNING id",
        (name, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S14B"})),
    )
    return int(rows[0][0])


def _revision(url: str, owner: int, connection: int) -> int:
    sql = f"SELECT '{SQL_SENTINEL}'::text AS id"
    with psycopg.connect(url) as conn:
        report = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id)"
            " VALUES (%s, 'ops-report', 'Ops report', %s) RETURNING id",
            (connection, owner),
        ).fetchone()
        assert report is not None
        revision = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no,"
            " seal_idempotency_key, source_draft_version, sql_text, sql_hash,"
            " bind_sql, visualization, sort_contract, budget, export_budget,"
            " export_allowed, param_contract_hash, schema_fingerprint, sealed_by)"
            " VALUES (%s, 1, 'ops-seal', 1, %s, %s, %s, 'table', %s, %s, %s,"
            " false, %s, %s, %s) RETURNING id",
            (
                report[0],
                sql,
                hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                sql,
                Jsonb(
                    [
                        {
                            "column": "id",
                            "direction": "asc",
                            "nulls": "last",
                            "tie_breaker": True,
                        }
                    ]
                ),
                Jsonb({}),
                Jsonb({}),
                "0" * 64,
                "c" * 64,
                owner,
            ),
        ).fetchone()
        assert revision is not None
    return int(revision[0])


def _finished(
    url: str,
    owner: int,
    trace: int,
    ago: timedelta,
    *,
    status: str = "succeeded",
    error: str | None = None,
    kind: str = "ext",
    connection: int | None = None,
    revision: int | None = None,
) -> None:
    """A terminal run that finished `ago` before now (add_run adds 1 s)."""
    add_run(
        url,
        trace=trace,
        user=owner,
        started=utc_now() - ago - timedelta(seconds=1),
        kind=kind,
        connection=connection,
        revision=revision,
        status=status,
        completeness="complete" if status == "succeeded" else None,
        error=error,
    )


def _lines(out: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in out.splitlines()]


def _metrics(out: str, minutes: int) -> list[dict[str, object]]:
    """The lines without their times, once times and key sets are checked."""
    lines = _lines(out)
    window = dict(lines[0])
    assert window["metric"] == "window"
    assert set(window) == WINDOW_KEYS
    start, end = str(window.pop("from")), str(window.pop("to"))
    for stamp in (start, end):
        assert base.TS_RE.fullmatch(stamp)
    assert datetime.fromisoformat(end) - datetime.fromisoformat(start) == timedelta(
        minutes=minutes
    )
    assert abs(datetime.fromisoformat(end) - utc_now()) < MINUTE
    result = [window]
    for line in lines[1:]:
        line = dict(line)
        if line["metric"] == "finished":
            assert set(line) == FINISHED_KEYS
            assert (line.pop("from"), line.pop("to")) == (start, end)
        else:
            assert line["metric"] == "running"
            assert set(line) == RUNNING_KEYS
            assert line.pop("at") == end
        result.append(line)
    return result


def _alerts(out: str) -> dict[str, dict[str, object]]:
    lines = _lines(out)
    assert [line["alert"] for line in lines] == ALERTS
    return {str(line["alert"]): line for line in lines}


def _evaluated(line: dict[str, object]) -> dict[str, object]:
    """A run alert without its 15-minute window, once the window is checked."""
    line = dict(line)
    start, end = str(line.pop("from")), str(line.pop("to"))
    assert datetime.fromisoformat(end) - datetime.fromisoformat(start) == timedelta(
        minutes=15
    )
    assert abs(datetime.fromisoformat(end) - utc_now()) < MINUTE
    return line


class _Api(ThreadingHTTPServer):
    reply: tuple[int, bytes]
    requests: list[str]


class _ReadyHandler(BaseHTTPRequestHandler):
    server: _Api

    def do_GET(self) -> None:
        self.server.requests.append(f"{self.command} {self.path}")
        status, body = self.server.reply
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def api() -> Iterator[_Api]:
    """A stand-in for `sqlplus serve` that answers /health/ready."""
    server = _Api(("127.0.0.1", 0), _ReadyHandler)
    server.reply = (200, json.dumps(READY).encode("utf-8"))
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _origin(server: _Api) -> str:
    host, port = server.server_address[:2]
    return f"http://{host}:{port}"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextlib.contextmanager
def _locked(url: str, table: str) -> Iterator[None]:
    """ACCESS EXCLUSIVE on `table` from another connection for the block."""
    locked, release = threading.Event(), threading.Event()

    def hold() -> None:
        with psycopg.connect(url) as conn:
            conn.execute(
                sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
                    sql.Identifier(table)
                )
            )
            locked.set()
            # Released by the test, or after 15 s if the command never gives up.
            release.wait(15)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert locked.wait(10)
    try:
        yield
    finally:
        release.set()
        holder.join(20)


def test_metrics_count_runs_by_connection_kind_status_and_class(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    assert (code, err) == (0, "")
    assert _metrics(out, 15) == [
        {
            "metric": "window",
            "window_minutes": 15,
            "finished": 0,
            "running": 0,
            "overdue": 0,
        }
    ]
    owner = base.add_user(db_url, LOGIN)
    first, second = (_connection(db_url, name) for name in NAMES)
    revision = _revision(db_url, owner, first)
    view = {"kind": "view", "connection": first, "revision": revision}
    _finished(db_url, owner, 1, 5 * MINUTE, **view)
    _finished(db_url, owner, 2, 6 * MINUTE, **view)
    _finished(db_url, owner, 3, 7 * MINUTE, status="failed", error="timeout", **view)
    _finished(
        db_url,
        owner,
        4,
        8 * MINUTE,
        status="failed",
        error="queue_timeout",
        connection=second,
    )
    _finished(db_url, owner, 5, 9 * MINUTE, status="cancelled", error="cancelled")
    _finished(db_url, owner, 6, 20 * MINUTE, connection=second)
    _finished(
        db_url,
        owner,
        7,
        120 * MINUTE,
        status="failed",
        error="timeout",
        connection=second,
    )
    # Running: one well inside its deadline, one the reaper would abort now.
    add_run(db_url, trace=8, user=owner, started=utc_now() - MINUTE, **view)
    add_run(
        db_url,
        trace=9,
        user=owner,
        started=utc_now() - timedelta(days=2),
        connection=second,
    )
    a, b = str(first), str(second)
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    assert (code, err) == (0, "")
    assert _metrics(out, 15) == [
        {
            "metric": "window",
            "window_minutes": 15,
            "finished": 5,
            "running": 2,
            "overdue": 1,
        },
        {
            "metric": "finished",
            "connection_id": a,
            "kind": "view",
            "status": "failed",
            "error_class": "timeout",
            "count": 1,
        },
        {
            "metric": "finished",
            "connection_id": a,
            "kind": "view",
            "status": "succeeded",
            "error_class": None,
            "count": 2,
        },
        {
            "metric": "finished",
            "connection_id": b,
            "kind": "ext",
            "status": "failed",
            "error_class": "queue_timeout",
            "count": 1,
        },
        {
            "metric": "finished",
            "connection_id": None,
            "kind": "ext",
            "status": "cancelled",
            "error_class": "cancelled",
            "count": 1,
        },
        {
            "metric": "running",
            "connection_id": a,
            "kind": "view",
            "count": 1,
            "overdue": 0,
        },
        {
            "metric": "running",
            "connection_id": b,
            "kind": "ext",
            "count": 1,
            "overdue": 1,
        },
    ]
    for needle in JOURNAL_SENTINELS:
        assert needle not in out
    code, out, err = run_cli(
        ["maintenance", "metrics", "--window-minutes", "30"], monkeypatch
    )
    assert (code, err) == (0, "")
    wide = _metrics(out, 30)
    assert wide[0] == {
        "metric": "window",
        "window_minutes": 30,
        "finished": 6,
        "running": 2,
        "overdue": 1,
    }
    assert wide[4] == {
        "metric": "finished",
        "connection_id": b,
        "kind": "ext",
        "status": "succeeded",
        "error_class": None,
        "count": 1,
    }
    assert len(wide) == 8


def test_metrics_lines_are_one_snapshot(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that finishes between the two queries is counted once, running."""
    from sqlplus import observability

    owner = base.add_user(db_url, "ops.snapshot")
    trace = add_run(db_url, trace=1, user=owner, started=utc_now() - MINUTE)
    count_running = observability.running_counts

    def finish_then_count(
        conn: psycopg.Connection, overdue_before: datetime
    ) -> list[observability.RunningCount]:
        with psycopg.connect(db_url) as other:
            other.execute(
                "UPDATE run SET status = 'failed', error_class = 'timeout',"
                " finished_at = clock_timestamp(), duration_ms = 1000"
                " WHERE trace_id = %s",
                (trace,),
            )
        return count_running(conn, overdue_before)

    monkeypatch.setattr(observability, "running_counts", finish_then_count)
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    assert (code, err) == (0, "")
    assert _metrics(out, 15)[0] == {
        "metric": "window",
        "window_minutes": 15,
        "finished": 0,
        "running": 1,
        "overdue": 0,
    }
    assert base.fetch(db_url, "SELECT status FROM run") == [("failed",)]


def test_the_window_is_half_open_on_finished_at(db_url: str) -> None:
    from sqlplus import observability

    owner = base.add_user(db_url, "ops.boundary")
    end = utc_now().replace(microsecond=0) - timedelta(hours=1)
    start = end - timedelta(minutes=15)
    tick = timedelta(microseconds=1)
    for trace, finished in enumerate([start - tick, start, end - tick, end], 1):
        add_run(
            db_url,
            trace=trace,
            user=owner,
            started=finished - timedelta(seconds=1),
            status="failed",
            error="timeout",
        )
    with psycopg.connect(db_url) as conn:
        counts = observability.finished_counts(conn, start, end)
    assert [
        (row.connection_id, row.kind, row.status, row.error_class, row.count)
        for row in counts
    ] == [(None, "ext", "failed", "timeout", 2)]


def test_alerts_are_ok_on_a_ready_api_and_a_quiet_journal(
    db_url: str, monkeypatch: pytest.MonkeyPatch, api: _Api
) -> None:
    code, out, err = run_cli(
        ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
    )
    assert (code, err) == (0, "")
    alerts = _alerts(out)
    assert api.requests == ["GET /health/ready"]
    assert alerts["assist_unavailable"] == {
        "alert": "assist_unavailable",
        "state": "ok",
        "checks": {"api": "ok", "assist": "ok", "migrations": "ok", "journal": "ok"},
    }
    assert _evaluated(alerts["queue_timeout"]) == {
        "alert": "queue_timeout",
        "state": "ok",
        "count": 0,
    }
    assert _evaluated(alerts["timeout_share"]) == {
        "alert": "timeout_share",
        "state": "ok",
        "timeouts": 0,
        "runs": 0,
        "threshold_percent": 10,
    }


def test_queue_alert_fires_on_a_rejection_within_15_minutes(
    db_url: str, monkeypatch: pytest.MonkeyPatch, api: _Api
) -> None:
    owner = base.add_user(db_url, "ops.queue")
    argv = ["maintenance", "alerts", "--api-url", _origin(api)]
    _finished(db_url, owner, 1, 16 * MINUTE, status="failed", error="queue_timeout")
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, err) == (0, "")
    assert _alerts(out)["queue_timeout"]["count"] == 0
    _finished(db_url, owner, 2, 14 * MINUTE, status="failed", error="queue_timeout")
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, err) == (1, "sqlplus: maintenance alerts: not ok: queue_timeout\n")
    alerts = _alerts(out)
    assert _evaluated(alerts["queue_timeout"]) == {
        "alert": "queue_timeout",
        "state": "firing",
        "count": 1,
    }
    share = alerts["timeout_share"]
    assert (share["state"], share["timeouts"], share["runs"]) == ("ok", 0, 1)


@pytest.mark.parametrize(
    ("timeouts", "others", "reaped", "state"),
    [
        # Exactly 10 % is not above 10 %.
        (1, 9, 0, "ok"),
        (1, 8, 0, "firing"),
        (2, 17, 0, "firing"),
        # A reaped run is not a timeout: still 1 of 10.
        (1, 8, 1, "ok"),
    ],
)
def test_timeout_share_fires_above_10_percent_of_finished_runs(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    api: _Api,
    timeouts: int,
    others: int,
    reaped: int,
    state: str,
) -> None:
    owner = base.add_user(db_url, "ops.share")
    outcomes = (
        [("failed", "timeout")] * timeouts
        + [("succeeded", None)] * others
        + [("aborted", "deadline_reaper")] * reaped
    )
    for trace, (status, error) in enumerate(outcomes, 1):
        _finished(db_url, owner, trace, 10 * MINUTE, status=status, error=error)
    # Neither timeouts before the window nor running runs are in the share.
    for trace in range(100, 105):
        _finished(db_url, owner, trace, 16 * MINUTE, status="failed", error="timeout")
    for trace in range(200, 205):
        add_run(db_url, trace=trace, user=owner, started=utc_now() - MINUTE)
    code, out, err = run_cli(
        ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
    )
    share = _evaluated(_alerts(out)["timeout_share"])
    assert share == {
        "alert": "timeout_share",
        "state": state,
        "timeouts": timeouts,
        "runs": len(outcomes),
        "threshold_percent": 10,
    }
    if state == "ok":
        assert (code, err) == (0, "")
    else:
        assert (code, err) == (
            1,
            "sqlplus: maintenance alerts: not ok: timeout_share\n",
        )


@pytest.mark.parametrize(
    ("status", "body", "checked"),
    [
        (200, json.dumps(READY).encode("utf-8"), "ok"),
        (503, json.dumps(NOT_READY).encode("utf-8"), "not_ready"),
        # /health/live, another service, or not JSON at all.
        (200, b'{"status":"ok"}', "not_ready"),
        (200, b'{"status":"api-body-sentinel"}', "not_ready"),
        (200, b"<html></html>", "not_ready"),
        # Both the status and a bounded body are checked, not only the JSON.
        (503, json.dumps(READY).encode("utf-8"), "not_ready"),
        (200, json.dumps(READY).encode("utf-8") + b" " * 5000, "not_ready"),
    ],
    ids=[
        "ready",
        "not-ready-503",
        "live-body",
        "foreign-body",
        "not-json",
        "ready-body-503",
        "oversized",
    ],
)
def test_assist_alert_reads_health_ready_of_the_api(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    api: _Api,
    status: int,
    body: bytes,
    checked: str,
) -> None:
    api.reply = (status, body)
    code, out, err = run_cli(
        ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
    )
    alerts = _alerts(out)
    assert alerts["assist_unavailable"] == {
        "alert": "assist_unavailable",
        "state": "ok" if checked == "ok" else "firing",
        "checks": {"api": checked, "assist": "ok", "migrations": "ok", "journal": "ok"},
    }
    # The journal is still read: the api being down hides no run alert.
    assert [alerts[name]["state"] for name in ALERTS[1:]] == ["ok", "ok"]
    if checked == "ok":
        assert (code, err) == (0, "")
    else:
        assert (code, err) == (
            1,
            "sqlplus: maintenance alerts: not ok: assist_unavailable\n",
        )
    for needle in ("api-body-sentinel", "Сервис", "health.not_ready"):
        assert needle not in out + err


def test_assist_alert_fires_when_nothing_listens_or_the_api_hangs(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    closed = _free_port()
    with socket.socket() as hung:
        # Accepted by the kernel backlog, never answered.
        hung.bind(("127.0.0.1", 0))
        hung.listen(8)
        for port in (closed, hung.getsockname()[1]):
            started = monotonic()
            code, out, err = run_cli(
                ["maintenance", "alerts", "--api-url", f"http://127.0.0.1:{port}"],
                monkeypatch,
            )
            elapsed = monotonic() - started
            # The api gets the ready timeout plus 2 s to answer; then the
            # database probe, bounded by the ready timeout as well.
            assert elapsed < 8.0
            alerts = _alerts(out)
            assert alerts["assist_unavailable"] == {
                "alert": "assist_unavailable",
                "state": "firing",
                "checks": {
                    "api": "unavailable",
                    "assist": "ok",
                    "migrations": "ok",
                    "journal": "ok",
                },
            }
            assert alerts["queue_timeout"]["state"] == "ok"
            assert (code, err) == (
                1,
                "sqlplus: maintenance alerts: not ok: assist_unavailable\n",
            )


@pytest.mark.parametrize(
    ("scheme", "serve_tls", "head"),
    [
        ("http", False, b"HTTP/1.1 200 OK\r\nX-Trickle: "),
        ("http", False, b"HTTP/1.1 200 OK\r\nContent-Length: 4000\r\n\r\n"),
        # A handshake record of 16 KiB: TLS waits for all of it.
        ("https", False, b"\x16\x03\x03\x40\x00"),
        # A completed handshake, then headers that trickle through TLS: the
        # TLS socket has the descriptor, the plain one it wrapped has none.
        ("https", True, b"HTTP/1.1 200 OK\r\nX-Trickle: "),
    ],
    ids=["headers", "body", "tls-handshake", "tls-headers"],
)
def test_the_api_probe_cuts_off_a_trickling_peer_at_one_deadline(
    scheme: str,
    serve_tls: bool,
    head: bytes,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A byte inside every socket timeout must not hold the probe.

    One deadline covers the connect, the TLS handshake, the headers and the
    body; when it passes, the connection is shut down and the peer sees it
    close.
    """
    from sqlplus import observability

    server_tls: ssl.SSLContext | None = None
    if serve_tls:
        ca = issue("SQLplus S14 test CA", authority=True)
        cert, key = issue("127.0.0.1", issuer=ca, ips=("127.0.0.1",)).write(
            tmp_path, "api"
        )
        server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_tls.load_cert_chain(cert, key)
        # The probe trusts the system store; this one trusts the test CA.
        monkeypatch.setattr(
            ssl,
            "create_default_context",
            functools.partial(
                ssl.create_default_context, cafile=str(ca.write(tmp_path, "ca")[0])
            ),
        )
    closed: list[float] = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def trickle() -> None:
            conn, _ = listener.accept()
            if server_tls is not None:
                conn.settimeout(5)
                conn = server_tls.wrap_socket(conn, server_side=True)
                conn.settimeout(None)
            with conn:
                conn.recv(4096)
                conn.sendall(head)
                # A byte every 0.1 s for at most 8 s: well inside the 1 s
                # socket timeout, far past the deadline.
                stop = monotonic() + 8
                while monotonic() < stop:
                    try:
                        readable = select.select([conn], [], [], 0.1)[0]
                        if readable and conn.recv(1) == b"":
                            break
                        conn.sendall(b"a")
                    except OSError:
                        break
                closed.append(monotonic())

        peer = threading.Thread(target=trickle, daemon=True)
        peer.start()
        port = listener.getsockname()[1]
        origin = observability.parse_api_origin(f"{scheme}://127.0.0.1:{port}")
        started = monotonic()
        state = observability.probe_api(origin, 1.0)
        elapsed = monotonic() - started
        peer.join(10)
    assert state == "unavailable"
    assert elapsed < 1.5
    assert closed and closed[0] - started < 2.5


def test_alerts_without_assist_fire_and_leave_the_run_alerts_unknown(
    monkeypatch: pytest.MonkeyPatch, api: _Api
) -> None:
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli(
        ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
    )
    assert _alerts(out) == {
        "assist_unavailable": {
            "alert": "assist_unavailable",
            "state": "firing",
            "checks": {
                "api": "ok",
                "assist": "unavailable",
                "migrations": "unknown",
                "journal": "unknown",
            },
        },
        "queue_timeout": {
            "alert": "queue_timeout",
            "state": "unknown",
            "count": None,
            "from": None,
            "to": None,
        },
        "timeout_share": {
            "alert": "timeout_share",
            "state": "unknown",
            "timeouts": None,
            "runs": None,
            "threshold_percent": 10,
            "from": None,
            "to": None,
        },
    }
    assert (code, err) == (
        1,
        "sqlplus: maintenance alerts: not ok:"
        " assist_unavailable, queue_timeout, timeout_share\n",
    )
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1", "nope"):
        assert secret not in out + err


@pytest.mark.parametrize(
    ("change", "migrations"),
    [
        ("DROP TABLE alembic_version", "missing"),
        ("DELETE FROM alembic_version", "missing"),
        ("UPDATE alembic_version SET version_num = 'deadbeef'", "mismatch"),
    ],
)
def test_alerts_off_the_migration_head_leave_the_run_alerts_unknown(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    api: _Api,
    change: str,
    migrations: str,
) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute(change)
    code, out, err = run_cli(
        ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
    )
    alerts = _alerts(out)
    assert alerts["assist_unavailable"] == {
        "alert": "assist_unavailable",
        "state": "firing",
        "checks": {
            "api": "ok",
            "assist": "ok",
            "migrations": migrations,
            "journal": "unknown",
        },
    }
    assert [alerts[name]["state"] for name in ALERTS[1:]] == ["unknown", "unknown"]
    assert code == 1
    assert err.startswith("sqlplus: maintenance alerts: not ok: assist_unavailable")


def test_alerts_bound_a_hung_revision_check_by_the_ready_timeout(
    db_url: str, monkeypatch: pytest.MonkeyPatch, api: _Api
) -> None:
    """The CLI's own probe gets the statement timeout /health/ready has."""
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    with _locked(db_url, "alembic_version"):
        started = monotonic()
        code, out, err = run_cli(
            ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
        )
        elapsed = monotonic() - started
    assert elapsed < 6.0
    alerts = _alerts(out)
    assert alerts["assist_unavailable"]["checks"] == {
        "api": "ok",
        "assist": "unavailable",
        "migrations": "unknown",
        "journal": "unknown",
    }
    assert [alerts[name]["state"] for name in ALERTS[1:]] == ["unknown", "unknown"]
    assert (code, err) == (
        1,
        "sqlplus: maintenance alerts: not ok:"
        " assist_unavailable, queue_timeout, timeout_share\n",
    )


def test_alerts_fire_on_a_locked_journal_and_name_it(
    db_url: str, monkeypatch: pytest.MonkeyPatch, api: _Api
) -> None:
    """A journal read that fails is `checks.journal`, not a healthy line."""
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    with _locked(db_url, "run"):
        started = monotonic()
        code, out, err = run_cli(
            ["maintenance", "alerts", "--api-url", _origin(api)], monkeypatch
        )
        elapsed = monotonic() - started
    # The session statement timeout of the CLI's probe bounds the read.
    assert elapsed < 8.0
    alerts = _alerts(out)
    assert alerts["assist_unavailable"] == {
        "alert": "assist_unavailable",
        "state": "firing",
        "checks": {
            "api": "ok",
            "assist": "ok",
            "migrations": "ok",
            "journal": "unavailable",
        },
    }
    assert [alerts[name]["state"] for name in ALERTS[1:]] == ["unknown", "unknown"]
    assert (code, err) == (
        1,
        "sqlplus: maintenance alerts: not ok:"
        " assist_unavailable, queue_timeout, timeout_share\n",
    )


def test_metrics_give_up_on_a_locked_journal_within_the_ready_timeout(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """lock_timeout is the ready timeout: a DDL holding `run` stops metrics."""
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    with _locked(db_url, "run"):
        started = monotonic()
        code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
        elapsed = monotonic() - started
    assert elapsed < 6.0
    assert (code, out, err) == (1, "", METRICS_TIMED_OUT)


def test_metrics_bound_every_journal_statement(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """statement_timeout bounds a slow plan and the ACCESS SHARE it holds."""
    from sqlplus import observability

    monkeypatch.setattr(observability, "METRICS_STATEMENT_TIMEOUT_MS", 300)
    # A plan gone slow: five seconds for one group.
    monkeypatch.setattr(
        observability,
        "FINISHED_SQL",
        "SELECT NULL::bigint, 'view', 'succeeded', NULL::text, 1::bigint"
        " FROM pg_sleep(5) WHERE %s::timestamptz < %s::timestamptz",
    )
    started = monotonic()
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    elapsed = monotonic() - started
    assert elapsed < 4.0
    assert (code, out, err) == (1, "", METRICS_TIMED_OUT)


class _Rows:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._rows = rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows


class _SessionClock:
    """A connection whose clock_timestamp() comes back in a DST zone.

    psycopg returns timestamptz in the session TimeZone, as this one does.
    """

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.isolation_level: object = None
        self.read_only = False

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    def execute(self, query: str, params: tuple[object, ...] = ()) -> _Rows:
        return _Rows([(self.now,)] if "clock_timestamp()" in query else [])


@pytest.mark.parametrize(
    "now",
    [
        # 01:30 EST: the second 01:30 of the day clocks fall back.
        datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=NEW_YORK),
        # 03:00:02 EDT: two seconds after clocks spring forward.
        datetime(2027, 3, 14, 3, 0, 2, tzinfo=NEW_YORK),
    ],
    ids=["fall-back", "spring-forward"],
)
@pytest.mark.parametrize("minutes", [15, 1440])
def test_windows_are_absolute_time_across_a_dst_change(
    now: datetime, minutes: int
) -> None:
    """Back from the session's wall clock, a day is 23 or 25 hours."""
    from sqlplus import observability

    conn = cast(psycopg.Connection, _SessionClock(now))
    lines = observability.metrics(conn, timedelta(minutes=minutes), lock_timeout_s=1)
    start = datetime.fromisoformat(str(lines[0]["from"]))
    end = datetime.fromisoformat(str(lines[0]["to"]))
    # In UTC: == between zones is False for a time in a fold (PEP 495).
    assert end == now.astimezone(timezone.utc)
    assert end - start == timedelta(minutes=minutes)


def test_overdue_running_runs_are_what_the_next_reap_aborts(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`overdue` uses the reaper's cutoff: deadline_at before now minus grace.

    An hour of grace instead of 5 s keeps the boundary run off the clock.
    """
    from sqlplus.execution import runs

    monkeypatch.setattr(runs, "REAPER_GRACE", timedelta(hours=1))
    owner = base.add_user(db_url, "ops.overdue")
    # add_run puts deadline_at a day after started_at: deadlines 2 h and
    # 30 min ago, and in an hour.
    for trace, past_deadline in enumerate([120 * MINUTE, 30 * MINUTE, -60 * MINUTE]):
        add_run(
            db_url,
            trace=trace + 1,
            user=owner,
            started=utc_now() - timedelta(days=1) - past_deadline,
        )
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    assert (code, err) == (0, "")
    assert _metrics(out, 15) == [
        {
            "metric": "window",
            "window_minutes": 15,
            "finished": 0,
            "running": 3,
            "overdue": 1,
        },
        {
            "metric": "running",
            "connection_id": None,
            "kind": "ext",
            "count": 3,
            "overdue": 1,
        },
    ]
    assert run_cli(["maintenance", "reap"], monkeypatch) == (0, "1\n", "")


def _ready_status(origin: str) -> int | None:
    host, port = origin.removeprefix("http://").rsplit(":", 1)
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    try:
        conn.request("GET", "/health/ready")
        return conn.getresponse().status
    except OSError:
        return None
    finally:
        conn.close()


def _kill_tree(processes: list[psutil.Process]) -> None:
    for process in processes:
        with contextlib.suppress(psutil.NoSuchProcess):
            process.kill()
    psutil.wait_procs(processes, timeout=10)


@contextlib.contextmanager
def _serve(url: str, log: Path) -> Iterator[tuple[str, list[psutil.Process]]]:
    """`sqlplus serve` through its console script, as the service unit runs it."""
    port = _free_port()
    env = dict(os.environ, SQLPLUS_DATABASE_URL=url)
    env["SQLPLUS_SECRET_KEY"] = secrets.token_urlsafe(32)
    name = "sqlplus.exe" if sys.platform == "win32" else "sqlplus"
    script = Path(sys.executable).parent / name
    command = [str(script), "serve", "--host", "127.0.0.1", "--port", str(port)]
    with log.open("wb") as out:
        launcher = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    origin = f"http://127.0.0.1:{port}"
    # On Windows the console script is a launcher of the interpreter.
    root = psutil.Process(launcher.pid)
    tree = [root]
    try:
        deadline = monotonic() + 60
        while _ready_status(origin) != 200:
            if launcher.poll() is not None or monotonic() > deadline:
                tail = log.read_bytes()[-2000:].decode("utf-8", "replace")
                pytest.fail(f"api is not ready: {tail}")
            sleep(0.25)
        tree = [root, *root.children(recursive=True)]
        yield origin, tree
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            tree = [*tree, *root.children(recursive=True)]
        _kill_tree(tree)
        launcher.wait(10)


def test_assist_alert_fires_when_the_api_process_is_down(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    argv = ["maintenance", "alerts"]
    with _serve(db_url, tmp_path / "api.log") as (origin, tree):
        code, out, err = run_cli([*argv, "--api-url", origin], monkeypatch)
        assert (code, err) == (0, "")
        assert [line["state"] for line in _alerts(out).values()] == ["ok"] * 3
        _kill_tree(tree)
        code, out, err = run_cli([*argv, "--api-url", origin], monkeypatch)
    alerts = _alerts(out)
    assert alerts["assist_unavailable"] == {
        "alert": "assist_unavailable",
        "state": "firing",
        "checks": {
            "api": "unavailable",
            "assist": "ok",
            "migrations": "ok",
            "journal": "ok",
        },
    }
    assert [alerts[name]["state"] for name in ALERTS[1:]] == ["ok", "ok"]
    assert (code, err) == (
        1,
        "sqlplus: maintenance alerts: not ok: assist_unavailable\n",
    )


def test_ready_reports_an_exhausted_assist_pool_as_unavailable(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirms the contract: the probe takes its connection from that pool.

    The default ready timeout (3 s): opening the eight connections must not
    race it on a loaded machine; the checkouts here wait longer.
    """
    with TestClient(create_app()) as client:
        assert client.get("/health/ready").status_code == 200
        pool = client.app.state.assist_pool
        checkout = functools.partial(pool.getconn, timeout=30)
        held = [client.portal.call(checkout) for _ in range(pool.max_size)]
        try:
            started = monotonic()
            exhausted = client.get("/health/ready")
            elapsed = monotonic() - started
        finally:
            for conn in held:
                client.portal.call(pool.putconn, conn)
        recovered = client.get("/health/ready")
    assert exhausted.status_code == 503
    assert exhausted.json()["details"] == {
        "message_key": "health.not_ready",
        "checks": {"assist": "unavailable", "migrations": "unknown"},
    }
    assert 2.5 < elapsed < 6.0
    assert recovered.status_code == 200
    assert recovered.json() == READY


def _plan(url: str, sql: str, params: tuple[object, ...]) -> str:
    """DATA_MODEL plan protocol: no seq scan, literal timestamptz, COSTS OFF."""
    with psycopg.connect(url) as conn:
        conn.execute("SET enable_seqscan = off")
        cursor = psycopg.ClientCursor(conn)
        cursor.execute("EXPLAIN (COSTS OFF) " + sql, params)
        return "\n".join(str(row[0]) for row in cursor.fetchall())


def test_metrics_and_alert_queries_use_the_run_indexes(db_url: str) -> None:
    from sqlplus import observability

    end = utc_now()
    finished = _plan(db_url, observability.FINISHED_SQL, (end - 15 * MINUTE, end))
    assert "Seq Scan" not in finished, finished
    assert "run_retention_idx" in finished, finished
    conditions = [line for line in finished.splitlines() if "Index Cond:" in line]
    assert any(
        "finished_at >=" in line and "finished_at <" in line for line in conditions
    ), finished
    running = _plan(db_url, observability.RUNNING_SQL, (end,))
    assert "Seq Scan" not in running, running
    # Both hold only what status = 'running' selects: no history is read.
    assert "run_reaper_idx" in running or "run_status_started_idx" in running, running


def test_metrics_without_assist_is_the_unavailable_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unlike alerts, which print it as their first line, metrics fail."""
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli(["maintenance", "metrics"], monkeypatch)
    assert (code, out) == (1, "")
    assert err == ("sqlplus: maintenance metrics: the assist database is unavailable\n")
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1"):
        assert secret not in err


@pytest.mark.parametrize("value", ["0", "+2", " 2", "2_0", "02", "1441", "x", ""])
def test_window_minutes_are_canonical_digits_up_to_1440(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    code, out, err = run_cli(
        ["maintenance", "metrics", "--window-minutes", value], monkeypatch
    )
    assert (code, out) == (2, "")
    assert err == (
        "sqlplus maintenance metrics: invalid arguments;"
        " see sqlplus maintenance metrics --help\n"
    )


def test_false_reject_control_a_day_is_the_widest_window(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out, err = run_cli(
        ["maintenance", "metrics", "--window-minutes", "1440"], monkeypatch
    )
    assert (code, err) == (0, "")
    assert _metrics(out, 1440)[0]["window_minutes"] == 1440


@pytest.mark.parametrize(
    "value",
    [
        "",
        "127.0.0.1:8000",
        "ftp://127.0.0.1:8000",
        "http://",
        "http://127.0.0.1:8000/",
        "http://127.0.0.1:8000/health/ready",
        "http://127.0.0.1:8000?x=1",
        "http://127.0.0.1:8000#x",
        # Userinfo without a password: a URL credential would need an
        # allowlist entry of tools/secret_scan.py for nothing more.
        "http://url-user-sentinel@127.0.0.1:8000",
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:08000",
        "http://127.0.0.1:+80",
        "http://127.0.0.1:8000\n",
        "http://exa mple:8000",
    ],
)
def test_api_url_is_an_http_origin(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    code, out, err = run_cli(["maintenance", "alerts", "--api-url", value], monkeypatch)
    assert (code, out) == (2, "")
    assert err == (
        "sqlplus maintenance alerts: invalid arguments;"
        " see sqlplus maintenance alerts --help\n"
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:8000", ("http", "127.0.0.1", 8000)),
        ("http://localhost", ("http", "localhost", 80)),
        ("https://sqlplus.example.test", ("https", "sqlplus.example.test", 443)),
        ("https://[::1]:8443", ("https", "::1", 8443)),
    ],
)
def test_false_reject_control_api_urls_are_origins(
    value: str, expected: tuple[str, str, int]
) -> None:
    args = cli.build_parser().parse_args(["maintenance", "alerts", "--api-url", value])
    origin = args.api_url
    assert (origin.scheme, origin.host, origin.port) == expected


def test_default_api_url_is_where_sqlplus_serve_listens() -> None:
    parser = cli.build_parser()
    origin = parser.parse_args(["maintenance", "alerts"]).api_url
    serve = parser.parse_args(["serve"])
    assert (origin.scheme, origin.host, origin.port) == ("http", serve.host, serve.port)


@pytest.mark.parametrize("command", MAINTENANCE)
def test_maintenance_commands_read_only_the_database_settings(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    api: _Api,
    tmp_path: Path,
    command: str,
) -> None:
    """A broken web root, target CA or master key is not theirs to check.

    A timer runs them while the api may be down for exactly such a reason;
    the units' UnsetEnvironment= stays as defence in depth.
    """
    from sqlplus.config import SettingsError, load_settings

    ca = tmp_path / "ca.pem"
    ca.write_text("not a certificate\n", encoding="utf-8")
    # A directory without index.html.
    monkeypatch.setenv("SQLPLUS_WEB_ROOT", str(tmp_path))
    monkeypatch.setenv("SQLPLUS_TARGET_SSLROOTCERT", str(ca))
    monkeypatch.setenv("SQLPLUS_SECRET_KEY_VERSION", "x")
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", "not an origin")
    monkeypatch.delenv("SQLPLUS_SECRET_KEY")
    argv = ["maintenance", command]
    if command == "alerts":
        argv += ["--api-url", _origin(api)]
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, err) == (0, "")
    assert out
    # Control: the full settings of serve refuse this environment.
    with pytest.raises(SettingsError):
        load_settings()


@pytest.mark.parametrize("command", MAINTENANCE)
@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("SQLPLUS_DATABASE_URL", None, "SQLPLUS_DATABASE_URL is missing or empty"),
        (
            "SQLPLUS_READY_TIMEOUT_S",
            "0",
            "SQLPLUS_READY_TIMEOUT_S must be a positive finite number of seconds",
        ),
    ],
    ids=["no-database-url", "zero-ready-timeout"],
)
def test_maintenance_commands_still_check_what_they_read(
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    variable: str,
    value: str | None,
    message: str,
) -> None:
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)
    code, out, err = run_cli(["maintenance", command], monkeypatch)
    assert (code, out, err) == (1, "", f"{message}\n")

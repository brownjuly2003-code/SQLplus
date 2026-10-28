"""S14a: M-SHUTDOWN (ACCEPTANCE §7.5) through the production lifecycle.

`sqlplus serve` runs as a process of its own through the console script that
systemd starts (docs/DEPLOY.md) and stops on a real signal: SIGTERM on POSIX,
CTRL_BREAK_EVENT to its process group on Windows, the graceful equivalent;
never TerminateProcess, which `taskkill /F` and Popen.terminate use there.
test_run_s3b5 drives the same drain inside one process through `handle_exit`;
here the operating system delivers the signal. In core an ask has nothing to
drain: without X1 every ask is HTTP 503 `extension_unavailable` (S10).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import secrets
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import httpx2 as httpx
import psutil
import psycopg
import pytest
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_export_s9a import PASSWORD, _seed, _user
from test_targets_s2c2 import _northwind_password

from sqlplus.execution.target import server_cursor_name

SESSION_COOKIE = "__Host-sqlplus_session"
# _seed of test_export_s9a names this variable in every connection it creates.
PASSWORD_VAR = "SQLPLUS_TARGET_PASSWORD_S9A"
# §7.5: active operations get 30 s, and the process is gone within 35 s.
GRACE_S = 30
EXIT_S = 35
# Longer than the grace, shorter than the export budget (60 s statement,
# 120 s overall): only the shutdown ends it.
LONG_SQL = "SELECT 1::integer AS id FROM (SELECT pg_sleep(45)) AS delay"
# Ends by itself early in the drain, inside the 5 s statement budget of a view.
SHORT_SQL = "SELECT 1::integer AS id FROM (SELECT pg_sleep(3)) AS delay"
PROBE_SQL = "SELECT 1::integer AS id"
LOG_FAILURES = (
    '"message_key":"http.unhandled"',
    "Traceback",
    "Task exception was never retrieved",
    "timeout graceful shutdown exceeded",
    "Application shutdown failed",
)


@dataclass(frozen=True)
class _Api:
    base_url: str
    launcher: subprocess.Popen[bytes]
    # The launcher and its children: on Windows the console script and the
    # venv python are launchers of the interpreter.
    tree: list[psutil.Process]
    names: list[str]
    log: Path


@dataclass(frozen=True)
class _Reply:
    # None: the connection ended without a response.
    status: int | None
    body: bytes
    ended: float


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


def _console_script() -> Path:
    """The `sqlplus` entry point of the environment the tests run in."""
    name = "sqlplus.exe" if sys.platform == "win32" else "sqlplus"
    script = Path(sys.executable).parent / name
    if not script.is_file():
        pytest.fail(f"{script} is missing: `uv sync --directory api` installs it")
    return script


@contextmanager
def _serve(url: str, directory: Path) -> Iterator[_Api]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = dict(os.environ, SQLPLUS_DATABASE_URL=url)
    env["SQLPLUS_SECRET_KEY"] = secrets.token_urlsafe(32)
    env[PASSWORD_VAR] = _northwind_password()
    log = directory / "api.log"
    command = [str(_console_script()), "serve", "--host", "127.0.0.1"]
    with log.open("wb") as out:
        launcher = subprocess.Popen(
            [*command, "--port", str(port)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            # A group of its own takes CTRL_BREAK_EVENT without the test.
            creationflags=(
                subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
            ),
        )
    base_url = f"http://127.0.0.1:{port}"
    tree: list[psutil.Process] = []
    try:
        deadline = monotonic() + 60
        while True:
            if launcher.poll() is not None:
                pytest.fail(f"api exited ({launcher.returncode}): {_tail(log)}")
            with contextlib.suppress(httpx.TransportError):
                if httpx.get(base_url + "/health/ready", timeout=5).status_code == 200:
                    break
            if monotonic() > deadline:
                pytest.fail(f"api is not ready after 60 s: {_tail(log)}")
            sleep(0.25)
        root = psutil.Process(launcher.pid)
        tree = [root, *root.children(recursive=True)]
        names = [f"{process.name()}:{process.pid}" for process in tree]
        yield _Api(base_url, launcher, tree, names, log)
    finally:
        # Only after a failure is anything left; it goes at once.
        leftover = list(tree)
        if launcher.poll() is None:
            with contextlib.suppress(psutil.NoSuchProcess):
                leftover += psutil.Process(launcher.pid).children(recursive=True)
        for process in leftover:
            with contextlib.suppress(psutil.NoSuchProcess):
                process.kill()
        launcher.wait(10)


def _tail(path: Path) -> str:
    return path.read_bytes()[-3000:].decode("utf-8", "replace")


def _gone_after(api: _Api, signalled: float, timeout: float) -> dict[str, float]:
    """Seconds from the signal until each process of the tree is gone."""
    left = dict(zip(api.names, api.tree, strict=True))
    gone: dict[str, float] = {}
    deadline = monotonic() + timeout
    while left and monotonic() < deadline:
        for name, process in list(left.items()):
            if not _alive(process):
                gone[name] = round(monotonic() - signalled, 2)
                del left[name]
        sleep(0.05)
    api.launcher.wait(5)
    return gone | dict.fromkeys(left, math.inf)


def _alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _graceful_stop(api: _Api) -> float:
    """The stop that systemd sends; the monotonic instant of the signal."""
    sent = monotonic()
    if sys.platform == "win32":
        os.kill(api.launcher.pid, signal.CTRL_BREAK_EVENT)
    else:
        api.launcher.send_signal(signal.SIGTERM)
    return sent


def _session(base_url: str, login: str) -> dict[str, str]:
    """Session headers; over plain HTTP the __Host- cookie goes by hand."""
    response = httpx.post(
        base_url + "/api/v1/auth/login",
        json={"login": login, "password": PASSWORD},
        timeout=30,
    )
    assert response.status_code == 200, response.text
    cookie = response.cookies.get(SESSION_COOKIE)
    assert cookie is not None
    return {
        "X-CSRF-Token": response.json()["csrf_token"],
        "Cookie": f"{SESSION_COOKIE}={cookie}",
    }


def _post(base_url: str, path: str, headers: Mapping[str, str]) -> _Reply:
    try:
        response = httpx.post(
            base_url + path,
            json={"parameters": {}},
            headers=dict(headers),
            timeout=60,
        )
    except httpx.TransportError:
        return _Reply(None, b"", monotonic())
    return _Reply(response.status_code, response.content, monotonic())


def _active_fetch(url: str, kind: str) -> UUID:
    """The run of `kind` once its named-cursor FETCH is active on the target."""
    deadline = monotonic() + 15
    with (
        psycopg.connect(url, autocommit=True) as assist,
        psycopg.connect(require_postgres(), autocommit=True) as admin,
    ):
        while monotonic() < deadline:
            row = assist.execute(
                "SELECT trace_id FROM run WHERE kind = %s", (kind,)
            ).fetchone()
            if row is not None and _fetching(admin, row[0]):
                return row[0]
            sleep(0.05)
    pytest.fail(f"no active {kind} fetch on the target within 15 s")


def _fetching(admin: psycopg.Connection, trace_id: UUID) -> bool:
    return (
        admin.execute(
            "SELECT 1 FROM pg_stat_activity WHERE query LIKE %s AND state = 'active'",
            (f"%{server_cursor_name(trace_id)}%",),
        ).fetchone()
        is not None
    )


def _assert_rejected(api: _Api, headers: Mapping[str, str], at: float) -> None:
    """A new view and a new export get 503 while the process is alive."""
    assert api.launcher.poll() is None, f"api exited at {at:.1f} s"
    for path in ("/api/v1/reports/s14a-probe/run", "/api/v1/reports/s14a-long/export"):
        reply = _post(api.base_url, path, headers)
        assert reply.status == 503, (at, path, reply)
        assert json.loads(reply.body)["error_class"] == "service_unavailable", reply


def _assert_clean_log(api: _Api) -> None:
    text = api.log.read_bytes().decode("utf-8", "replace")
    found = [marker for marker in LOG_FAILURES if marker in text]
    assert not found, (found, _tail(api.log))


def test_signal_drains_30_s_cancels_the_rest_and_exits_within_35_s(
    db_url: str, tmp_path: Path
) -> None:
    owner_id = _user(db_url, "s14a-owner", "author")
    user_id = _user(db_url, "s14a-user")
    for slug, sql_text in (
        ("s14a-long", LONG_SQL),
        ("s14a-short", SHORT_SQL),
        ("s14a-probe", PROBE_SQL),
    ):
        _seed(
            db_url, owner_id=owner_id, slug=slug, sql_text=sql_text, exporters=[user_id]
        )
    # The pool outlives the process: after a failure the requests in flight
    # end with it instead of holding the test.
    with ThreadPoolExecutor(max_workers=2) as pool, _serve(db_url, tmp_path) as api:
        headers = _session(api.base_url, "s14a-user")
        export = pool.submit(
            _post, api.base_url, "/api/v1/reports/s14a-long/export", headers
        )
        export_trace = _active_fetch(db_url, "export")
        view = pool.submit(
            _post, api.base_url, "/api/v1/reports/s14a-short/run", headers
        )
        _active_fetch(db_url, "view")
        signalled = _graceful_stop(api)
        sleep(1)
        _assert_rejected(api, headers, monotonic() - signalled)
        # A second signal does not cut the drain short: uvicorn's own exit on
        # a repeated signal belongs to the application here.
        _graceful_stop(api)
        finished = view.result(timeout=15)
        assert finished.status == 200, finished
        assert json.loads(finished.body.splitlines()[-1])["error"] is None, finished
        sleep(max(0.0, signalled + GRACE_S - 5 - monotonic()))
        _assert_rejected(api, headers, monotonic() - signalled)
        gone = _gone_after(api, signalled, EXIT_S + 10)
        exit_s = max(gone.values())
        cancelled = export.result(timeout=15)
        assert GRACE_S <= exit_s <= EXIT_S, (gone, _tail(api.log))
        assert api.launcher.returncode == 0, _tail(api.log)
        # The export had its 30 s; it ended with the cancel, not before.
        assert cancelled.ended - signalled >= GRACE_S, cancelled
        # API.md: a cancelled run whose response had not started is 499, or
        # the connection ends without a response.
        assert cancelled.status in (499, None), cancelled
        if cancelled.status == 499:
            assert json.loads(cancelled.body)["error_class"] == "cancelled", cancelled
        print(
            f"M-SHUTDOWN {sys.platform}: gone {gone} "
            f"export={cancelled.status} after {cancelled.ended - signalled:.2f} s "
            f"view after {finished.ended - signalled:.2f} s"
        )
        _assert_clean_log(api)
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT kind, status, error_class FROM run ORDER BY started_at"
        ).fetchall()
    # The probes never became runs; the natural outcome stays.
    assert rows == [("export", "cancelled", "cancelled"), ("view", "succeeded", None)]
    with psycopg.connect(require_postgres(), autocommit=True) as admin:
        assert not _fetching(admin, export_trace)


def test_signal_without_operations_exits_at_once(db_url: str, tmp_path: Path) -> None:
    with _serve(db_url, tmp_path) as api:
        gone = _gone_after(api, _graceful_stop(api), 10)
        assert max(gone.values()) < 5, (gone, _tail(api.log))
        assert api.launcher.returncode == 0, _tail(api.log)
        _assert_clean_log(api)

"""S3b5 cancellation watcher and draining controls."""

from __future__ import annotations

import asyncio
import json
import signal
import socket
import threading
from collections.abc import Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_run_s3b4 import BASE_URL, PASSWORD, _login, _seed_report, _user
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.cli import DrainingServer, UVICORN_LOG_CONFIG
from sqlplus.execution.admission import AdmissionQueue, StreamError
from sqlplus.execution.budget import PROFILE_DEFAULTS, resolve_budget
from sqlplus.execution.runs import RunRow, TerminalOutcome, reap_runs
from sqlplus.execution.stream import RunStream, open_run_stream
from sqlplus.execution.target import server_cursor_name, target_error
from sqlplus.execution.watch import RunSupervisor, RunWatcher
from sqlplus.loop import loop_factory
from sqlplus.routes.run import _WatchedStreamingResponse


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S3B4", _northwind_password())
        upgrade_head()
        yield url


@contextmanager
def _socket_server(app, *, grace_seconds: float = 30.0):
    ready = threading.Event()
    failures: list[BaseException] = []
    loops: list[asyncio.AbstractEventLoop] = []

    class ReadyServer(DrainingServer):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets=sockets)
            ready.set()

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        access_log=False,
        log_config=UVICORN_LOG_CONFIG,
        loop="none",
        lifespan="on",
        timeout_graceful_shutdown=4,
    )
    server = ReadyServer(config, app, grace_seconds=grace_seconds)

    def serve() -> None:
        async def run() -> None:
            loops.append(asyncio.get_running_loop())
            await server.serve(sockets=[listener])

        try:
            asyncio.run(run(), loop_factory=loop_factory)
        except BaseException as error:
            failures.append(error)
            ready.set()

    thread = threading.Thread(target=serve, name="s3b5-socket-server")
    thread.start()
    try:
        assert ready.wait(8), "socket server did not start"
        assert not failures, failures
        yield server, loops[0], port, thread
    finally:
        if thread.is_alive():
            loops[0].call_soon_threadsafe(server.handle_exit, signal.SIGTERM, None)
            thread.join(8)
        listener.close()
        assert not thread.is_alive(), "socket server did not stop"
        assert not failures, failures


def test_draining_rejects_new_run_without_target_and_preserves_valid_control(
    db_url: str,
) -> None:
    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    with TestClient(
        create_app(), base_url=BASE_URL, raise_server_exceptions=False
    ) as client:
        headers = _login(client, "s3b5-viewer")
        control = client.post(
            "/api/v1/reports/s3b4-report/run",
            json={"parameters": {}},
            headers=headers,
        )
        assert control.status_code == 200, control.text
        assert b'"completeness":"complete"' in control.content
        attempts = client.app.state.target_pools.connect_counter.attempts
        client.portal.call(client.app.state.run_supervisor.begin_drain)
        denied = client.post(
            "/api/v1/reports/s3b4-report/run",
            json={"parameters": {}},
            headers=headers,
        )
        assert denied.status_code == 503, denied.text
        assert denied.json()["error_class"] == "service_unavailable"
        assert client.app.state.target_pools.connect_counter.attempts == attempts
    with psycopg.connect(db_url) as connection:
        assert connection.execute(
            "SELECT status FROM run ORDER BY started_at"
        ).fetchall() == [("succeeded",)]


def test_queued_socket_disconnect_finishes_without_target_lease(db_url: str) -> None:
    import httpx2 as httpx

    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    app = create_app()

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE_URL
            ) as client,
        ):
            login = await client.post(
                "/api/v1/auth/login",
                json={"login": "s3b5-viewer", "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            queue = app.state.admission
            async with queue._condition:
                queue._users[viewer_id] = 100
            disconnected = asyncio.Event()
            first_receive = True
            body = b'{"parameters":{}}'
            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "https",
                "path": "/api/v1/reports/s3b4-report/run",
                "raw_path": b"/api/v1/reports/s3b4-report/run",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cookie", f"__Host-sqlplus_session={cookie}".encode()),
                    (b"x-csrf-token", login.json()["csrf_token"].encode()),
                ],
                "client": ("testclient", 12345),
                "server": ("testserver", 443),
            }

            async def receive() -> dict[str, object]:
                nonlocal first_receive
                if first_receive:
                    first_receive = False
                    return {"type": "http.request", "body": body, "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(_message: dict[str, object]) -> None:
                pass

            request_task = asyncio.create_task(app(scope, receive, send))
            try:
                async with asyncio.timeout(5):
                    while not queue._waiters:
                        await asyncio.sleep(0.01)
                disconnected.set()
                await asyncio.wait_for(request_task, 5)
                async with asyncio.timeout(5):
                    while True:
                        async with app.state.assist_pool.connection() as conn:
                            row = await (
                                await conn.execute(
                                    "SELECT status, error_class FROM run"
                                )
                            ).fetchone()
                        if row == ("cancelled", "cancelled"):
                            break
                        await asyncio.sleep(0.01)
                assert app.state.target_pools.connect_counter.attempts == 0
                assert queue._connections == {}
            finally:
                disconnected.set()
                async with queue._condition:
                    queue._users[viewer_id] = 0
                    queue._condition.notify_all()
                if not request_task.done():
                    request_task.cancel()
                    await asyncio.gather(request_task, return_exceptions=True)

    asyncio.run(scenario())


def test_real_socket_disconnect_cancels_named_fetch_and_reuses_pool(
    db_url: str,
) -> None:
    import httpx2 as httpx

    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    connection_id, _ = _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id FROM (SELECT pg_sleep(8)) AS delay",
    )
    app = create_app()
    with _socket_server(app) as (_server, loop, port, _thread):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"login": "s3b5-viewer", "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            body = b'{"parameters":{}}'
            with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
                raw.settimeout(5)
                raw.sendall(
                    b"POST /api/v1/reports/s3b4-report/run HTTP/1.1\r\n"
                    + f"Host: 127.0.0.1:{port}\r\n".encode()
                    + b"Content-Type: application/json\r\n"
                    + f"Cookie: __Host-sqlplus_session={cookie}\r\n".encode()
                    + f"X-CSRF-Token: {login.json()['csrf_token']}\r\n".encode()
                    + f"Content-Length: {len(body)}\r\n\r\n".encode()
                    + body
                )
                response_start = raw.recv(4096)
                assert b"200 OK" in response_start, response_start
                with (
                    psycopg.connect(db_url, autocommit=True) as assist,
                    psycopg.connect(require_postgres(), autocommit=True) as admin,
                ):
                    row = assist.execute(
                        "SELECT trace_id FROM run WHERE user_id = %s",
                        (viewer_id,),
                    ).fetchone()
                    assert row is not None
                    trace_id = row[0]
                    cursor = server_cursor_name(trace_id)
                    deadline = monotonic() + 5
                    backend_pid = None
                    while monotonic() < deadline:
                        activity = admin.execute(
                            "SELECT pid FROM pg_stat_activity WHERE query LIKE %s "
                            "AND state = 'active'",
                            (f"%{cursor}%",),
                        ).fetchone()
                        if activity is not None:
                            backend_pid = activity[0]
                            break
                        sleep(0.01)
                    assert backend_pid is not None, "named fetch was not active"
                    disconnected_at = monotonic()
                    raw.shutdown(socket.SHUT_RDWR)
                # The socket is closed by the context manager below.
            with (
                psycopg.connect(db_url, autocommit=True) as assist,
                psycopg.connect(require_postgres(), autocommit=True) as admin,
            ):
                deadline = disconnected_at + 5
                while monotonic() < deadline:
                    terminal = assist.execute(
                        "SELECT status, error_class FROM run WHERE trace_id = %s",
                        (trace_id,),
                    ).fetchone()
                    activity = admin.execute(
                        "SELECT state, xact_start FROM pg_stat_activity WHERE pid = %s",
                        (backend_pid,),
                    ).fetchone()
                    if terminal == ("cancelled", "cancelled") and (
                        activity is None
                        or (activity[0] != "active" and activity[1] is None)
                    ):
                        break
                    sleep(0.01)
                assert terminal == ("cancelled", "cancelled")
                assert activity is None or (
                    activity[0] != "active" and activity[1] is None
                )

            async def control() -> tuple[int, object]:
                async def load_row():
                    async with app.state.assist_pool.connection() as conn:
                        row = await (
                            await conn.execute(
                                "SELECT id, host, port, dbname, username, sslmode, "
                                "secret_provider, secret_payload, max_concurrency, "
                                "is_active FROM connection WHERE id = %s",
                                (connection_id,),
                            )
                        ).fetchone()
                    assert row is not None
                    return dict(
                        zip(
                            (
                                "id",
                                "host",
                                "port",
                                "dbname",
                                "username",
                                "sslmode",
                                "secret_provider",
                                "secret_payload",
                                "max_concurrency",
                                "is_active",
                            ),
                            row,
                            strict=True,
                        )
                    )

                async with app.state.target_pools.lease(
                    connection_id, load_row, timeout_s=5
                ) as target:
                    value = await (await target.execute("SELECT 1")).fetchone()
                    return target.info.backend_pid, value

            pid, result = asyncio.run_coroutine_threadsafe(control(), loop).result(5)
            assert result == (1,)
            assert pid == backend_pid
            status = client.get(
                f"/api/v1/runs/{trace_id}",
                headers={"Cookie": f"__Host-sqlplus_session={cookie}"},
            )
            assert status.status_code == 200, status.text
            assert status.json()["status"] == "cancelled"


@pytest.mark.parametrize(
    ("close_fails", "stream_close_fails"),
    [(False, False), (True, False), (False, True)],
)
def test_watcher_closes_unclaimed_stream_and_records_terminal(
    close_fails: bool, stream_close_fails: bool
) -> None:
    async def scenario() -> None:
        now = datetime.now(UTC)
        supervisor = RunSupervisor()

        async def receive() -> dict[str, object]:
            await asyncio.Future()
            raise AssertionError("unreachable")

        watcher = RunWatcher(
            supervisor=supervisor,
            run=RunRow(uuid4(), "running", now, now + timedelta(seconds=20), "0" * 64),
            committed_monotonic=monotonic(),
            admission=AdmissionQueue(),
            assist_pool=object(),
            receive=receive,
        )
        released = asyncio.Event()
        written = asyncio.Event()

        class Target:
            async def cancel_safe(self) -> None:
                if close_fails:
                    raise OSError("cancel failed")

            async def close(self) -> None:
                raise OSError("close failed")

        class Stream:
            async def aclose(self) -> None:
                watcher.released()
                released.set()
                if stream_close_fails:
                    raise OSError("stream close failed")

        async def write_terminal() -> None:
            written.set()

        watcher._write_terminal = write_terminal
        watcher.waiting()
        watcher.leased(Target())
        watcher.bind_stream(Stream())
        route_task = asyncio.create_task(asyncio.sleep(0))
        await route_task
        watcher._operation = route_task
        watcher.cancel("deadline")
        await asyncio.wait_for(watcher.wait_finished(), 0.5)
        assert released.is_set()
        assert written.is_set()

    asyncio.run(scenario())


def test_cancel_waiter_frees_queued_slot_under_admission_lock() -> None:
    async def scenario() -> None:
        queue = AdmissionQueue()
        budget = resolve_budget(
            "view", max_concurrent_runs=2, connection_max_concurrency=1
        )

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                yield object()

        async with queue.lease(
            Registry(), 1, 7, None, budget, deadline=monotonic() + 5
        ):

            async def queued() -> None:
                async with queue.lease(
                    Registry(), 1, 7, None, budget, deadline=monotonic() + 5
                ):
                    pytest.fail("cancelled waiter acquired a target")

            task = asyncio.create_task(queued())
            async with asyncio.timeout(2):
                while len(queue._queues[7]) != 1:
                    await asyncio.sleep(0.01)
            assert queue._users[1] == 2
            assert await queue.cancel_waiter(task)
            assert queue._users[1] == 1
            assert list(queue._queues[7]) == []
            with pytest.raises(StreamError) as error:
                await task
            assert error.value.error_class == "cancelled"

    asyncio.run(scenario())


def test_queued_deadline_finishes_without_target_lease(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PROFILE_DEFAULTS["view"], "overall_timeout_ms", 200)
    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    with TestClient(
        create_app(), base_url=BASE_URL, raise_server_exceptions=False
    ) as client:
        headers = _login(client, "s3b5-viewer")
        queue = client.app.state.admission

        async def occupy_user_slots() -> None:
            async with queue._condition:
                queue._users[viewer_id] = 100

        async def free_user_slots() -> None:
            async with queue._condition:
                queue._users[viewer_id] = 0
                queue._condition.notify_all()

        client.portal.call(occupy_user_slots)
        try:
            response = client.post(
                "/api/v1/reports/s3b4-report/run",
                json={"parameters": {}},
                headers=headers,
            )
            assert response.status_code == 504, response.text
            assert response.json()["error_class"] == "timeout"
            assert client.app.state.target_pools.connect_counter.attempts == 0
            assert queue._connections == {}
        finally:
            client.portal.call(free_user_slots)
    with psycopg.connect(db_url) as connection:
        assert connection.execute("SELECT status, error_class FROM run").fetchall() == [
            ("failed", "timeout")
        ]


@pytest.mark.parametrize(
    ("cause", "expected"),
    [("disconnect", ("cancelled", "cancelled")), ("deadline", ("failed", "timeout"))],
)
def test_aclose_and_sqlstate_57014_follow_recorded_cause(
    monkeypatch: pytest.MonkeyPatch, cause: str, expected: tuple[str, str]
) -> None:
    import sqlplus.execution.stream as stream_module

    async def scenario() -> None:
        now = datetime.now(UTC)
        run = RunRow(uuid4(), "running", now, now + timedelta(seconds=20), "0" * 64)

        async def receive() -> dict[str, object]:
            await asyncio.Future()
            raise AssertionError("unreachable")

        watcher = RunWatcher(
            supervisor=RunSupervisor(),
            run=run,
            committed_monotonic=monotonic(),
            admission=AdmissionQueue(),
            assist_pool=object(),
            receive=receive,
        )
        watcher.cause = cause
        outcomes: list[TerminalOutcome] = []

        @asynccontextmanager
        async def connection():
            yield object()

        class Pool:
            def connection(self):
                return connection()

        async def finish(
            _connection: object, _trace_id: UUID, outcome: TerminalOutcome
        ):
            outcomes.append(outcome)
            return (run.trace_id, outcome.status, outcome.completeness)

        monkeypatch.setattr(stream_module, "finish_run_async", finish)
        stream = RunStream(
            run=run,
            budget=resolve_budget("view"),
            assist_pool=Pool(),
            stack=AsyncExitStack(),
            cursor=object(),
            columns=(),
            header=b"header\n",
            deadline=watcher.deadline,
            started=watcher.started,
            watcher=watcher,
        )
        await stream.aclose()
        assert [(item.status, item.error_class) for item in outcomes] == [expected]
        assert (
            watcher.error_class(
                target_error(psycopg.errors.QueryCanceled("cancelled")).error_class
            )
            == expected[1]
        )
        assert watcher.error_class("connection") == "connection"

    asyncio.run(scenario())


def test_overall_deadline_during_named_fetch_emits_timeout_trailer(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx2 as httpx

    monkeypatch.setitem(PROFILE_DEFAULTS["view"], "overall_timeout_ms", 2_000)
    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id FROM (SELECT pg_sleep(4)) AS delay",
    )
    app = create_app()
    with _socket_server(app) as (_server, _loop, port, _thread):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=6) as client:
            headers = _login(client, "s3b5-viewer")
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            headers["Cookie"] = f"__Host-sqlplus_session={cookie}"
            with client.stream(
                "POST",
                "/api/v1/reports/s3b4-report/run",
                json={"parameters": {}},
                headers=headers,
            ) as response:
                assert response.status_code == 200
                lines = response.iter_lines()
                header = json.loads(next(lines))
                assert header["type"] == "header"
                trace_id = UUID(header["trace_id"])
                cursor = server_cursor_name(trace_id)
                with psycopg.connect(require_postgres(), autocommit=True) as admin:
                    deadline = monotonic() + 1.5
                    while monotonic() < deadline:
                        active = admin.execute(
                            "SELECT 1 FROM pg_stat_activity WHERE query LIKE %s "
                            "AND state = 'active'",
                            (f"%{cursor}%",),
                        ).fetchone()
                        if active is not None:
                            break
                        sleep(0.01)
                    assert active is not None, "named fetch was not active"
                trailers = [json.loads(line) for line in lines]
                assert trailers[-1]["type"] == "trailer"
                assert trailers[-1]["error"]["error_class"] == "timeout"
            status = client.get(
                f"/api/v1/runs/{trace_id}", headers={"Cookie": headers["Cookie"]}
            )
            assert status.status_code == 200, status.text
            assert (status.json()["status"], status.json()["error_class"]) == (
                "failed",
                "timeout",
            )


@pytest.mark.parametrize("reaper_first", [True, False])
def test_http_terminal_cas_preserves_first_winner(
    db_url: str, reaper_first: bool
) -> None:
    import httpx2 as httpx

    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id FROM (SELECT pg_sleep(1)) AS delay",
    )
    app = create_app()

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE_URL, timeout=8
            ) as client,
        ):
            login = await client.post(
                "/api/v1/auth/login",
                json={"login": "s3b5-viewer", "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
            task = asyncio.create_task(
                client.post(
                    "/api/v1/reports/s3b4-report/run",
                    json={"parameters": {}},
                    headers={"X-CSRF-Token": login.json()["csrf_token"]},
                )
            )
            async with asyncio.timeout(3):
                while True:
                    async with app.state.assist_pool.connection() as connection:
                        row = await (
                            await connection.execute(
                                "SELECT trace_id FROM run WHERE user_id = %s",
                                (viewer_id,),
                            )
                        ).fetchone()
                    if row is not None:
                        break
                    await asyncio.sleep(0.01)
            trace_id = row[0]
            cutoff = datetime.now(UTC) + timedelta(days=1)
            if reaper_first:
                assert not task.done()
                with psycopg.connect(db_url) as connection:
                    assert reap_runs(connection, cutoff=cutoff) == [trace_id]
            response = await task
            assert response.status_code == 200, response.text
            trailer = json.loads(response.content.splitlines()[-1])
            assert trailer["type"] == "trailer"
            if not reaper_first:
                with psycopg.connect(db_url) as connection:
                    assert reap_runs(connection, cutoff=cutoff) == []
            expected = (
                ("aborted", "deadline_reaper") if reaper_first else ("succeeded", None)
            )
            status = await client.get(f"/api/v1/runs/{trace_id}")
            assert status.status_code == 200, status.text
            assert (status.json()["status"], status.json()["error_class"]) == expected
            assert (
                None if trailer["error"] is None else trailer["error"]["error_class"]
            ) == expected[1]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("query_seconds", "grace_seconds", "expected"),
    [(4, 1.0, "cancelled"), (1.5, 3.0, "succeeded")],
)
def test_signal_drains_rejects_new_run_and_preserves_active_outcome(
    db_url: str, query_seconds: float, grace_seconds: float, expected: str
) -> None:
    import httpx2 as httpx

    owner_id = _user(db_url, "s3b5-owner", "author")
    viewer_id = _user(db_url, "s3b5-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text=(
            f"SELECT 1::integer AS id FROM (SELECT pg_sleep({query_seconds})) AS delay"
        ),
    )
    app = create_app()
    with _socket_server(app, grace_seconds=grace_seconds) as (
        server,
        loop,
        port,
        server_thread,
    ):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=8) as client:
            headers = _login(client, "s3b5-viewer")
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
            headers["Cookie"] = f"__Host-sqlplus_session={cookie}"
            run_result: list[httpx.Response] = []
            run_errors: list[Exception] = []

            def run_request() -> None:
                try:
                    with httpx.Client(
                        base_url=f"http://127.0.0.1:{port}", timeout=8
                    ) as run_client:
                        run_result.append(
                            run_client.post(
                                "/api/v1/reports/s3b4-report/run",
                                json={"parameters": {}},
                                headers=headers,
                            )
                        )
                except Exception as error:  # noqa: BLE001
                    run_errors.append(error)

            run_thread = threading.Thread(target=run_request, name="s3b5-active-run")
            run_thread.start()
            with (
                psycopg.connect(db_url, autocommit=True) as assist,
                psycopg.connect(require_postgres(), autocommit=True) as admin,
            ):
                active = None
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    row = assist.execute(
                        "SELECT trace_id FROM run WHERE user_id = %s", (viewer_id,)
                    ).fetchone()
                    if row is not None:
                        cursor = server_cursor_name(row[0])
                        active = admin.execute(
                            "SELECT 1 FROM pg_stat_activity WHERE query LIKE %s "
                            "AND state = 'active'",
                            (f"%{cursor}%",),
                        ).fetchone()
                        if active is not None:
                            break
                    sleep(0.01)
                assert active is not None, "named fetch was not active at shutdown"
                attempts = app.state.target_pools.connect_counter.attempts
                signalled_at = monotonic()
                loop.call_soon_threadsafe(server.handle_exit, signal.SIGTERM, None)
                deadline = monotonic() + 2
                while monotonic() < deadline and not app.state.run_supervisor.draining:
                    sleep(0.01)
                assert app.state.run_supervisor.draining
                denied = client.post(
                    "/api/v1/reports/s3b4-report/run",
                    json={"parameters": {}},
                    headers=headers,
                )
                assert denied.status_code == 503, denied.text
                assert app.state.target_pools.connect_counter.attempts == attempts
            run_thread.join(8)
            server_thread.join(8)
            assert not run_thread.is_alive(), "active request did not finish"
            assert not server_thread.is_alive(), "server did not exit after drain"
            assert server.should_exit
            assert monotonic() - signalled_at < 35
            assert not run_errors, run_errors
            assert len(run_result) == 1
            assert run_result[0].status_code == 200
            error = json.loads(run_result[0].content.splitlines()[-1])["error"]
            if expected == "succeeded":
                assert error is None
            else:
                # The client is still connected: after the header the cancel
                # ends the stream with a cancelled trailer, not a cut body.
                assert error["error_class"] == "cancelled", error
    with psycopg.connect(db_url) as connection:
        rows = connection.execute(
            "SELECT status, error_class FROM run ORDER BY started_at"
        ).fetchall()
        assert rows == [(expected, None if expected == "succeeded" else "cancelled")]


def test_signal_closes_admission_before_next_event_loop_turn() -> None:
    async def scenario() -> None:
        supervisor = RunSupervisor()
        app = SimpleNamespace(state=SimpleNamespace(run_supervisor=supervisor))
        server = DrainingServer(uvicorn.Config(app, loop="none"), app)
        server.handle_exit(signal.SIGTERM, None)
        assert supervisor.draining
        assert not await supervisor.reserve()
        assert server._drain_task is not None
        await server._drain_task
        assert server.should_exit

    asyncio.run(scenario())


def test_response_forgets_watcher_when_stream_close_fails() -> None:
    async def scenario() -> None:
        forgotten = asyncio.Event()

        class Stream:
            async def aclose(self) -> None:
                raise OSError("stream cleanup failed")

        class Watcher:
            async def close(self) -> None:
                forgotten.set()

        async def records():
            yield b"ok\n"

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message: dict[str, object]) -> None:
            pass

        response = _WatchedStreamingResponse(records(), Watcher(), Stream())
        with pytest.raises(OSError, match="stream cleanup failed"):
            await response(
                {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}},
                receive,
                send,
            )
        assert forgotten.is_set()

    asyncio.run(scenario())


def test_cancel_request_finishes_before_target_lease_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlplus.execution.stream as stream_module

    async def scenario() -> None:
        now = datetime.now(UTC)
        started = monotonic()
        run = RunRow(uuid4(), "running", now, now + timedelta(seconds=30), "0" * 64)
        queue = AdmissionQueue()
        cancel_started = asyncio.Event()
        allow_cancel = asyncio.Event()
        operation_started = asyncio.Event()
        allow_operation_end = asyncio.Event()
        returned = asyncio.Event()

        class Target:
            async def cancel_safe(self) -> None:
                cancel_started.set()
                await allow_cancel.wait()

        target = Target()

        class Registry:
            @asynccontextmanager
            async def lease(self, connection_id, load_row, *, timeout_s):
                try:
                    yield target
                finally:
                    returned.set()

        @asynccontextmanager
        async def transaction(*args, **kwargs):
            yield

        async def describe(*args, **kwargs):
            operation_started.set()
            await allow_operation_end.wait()
            raise StreamError("driver")

        @asynccontextmanager
        async def connection():
            yield object()

        class Pool:
            def connection(self):
                return connection()

        async def finish(*args):
            return None

        async def receive() -> dict[str, object]:
            await asyncio.Future()
            raise AssertionError("unreachable")

        monkeypatch.setattr(stream_module, "target_transaction_async", transaction)
        monkeypatch.setattr(stream_module, "describe_query_async", describe)
        monkeypatch.setattr(stream_module, "finish_run_async", finish)
        watcher = RunWatcher(
            supervisor=RunSupervisor(),
            run=run,
            committed_monotonic=started,
            admission=queue,
            assist_pool=Pool(),
            receive=receive,
        )
        watcher._write_terminal = finish

        async def operation() -> None:
            try:
                await open_run_stream(
                    run=run,
                    committed_monotonic=started,
                    user_id=1,
                    connection_id=1,
                    registry=Registry(),
                    load_row=None,
                    admission=queue,
                    assist_pool=Pool(),
                    bind_sql="SELECT 1",
                    bound_values=(),
                    expected_fingerprint="0" * 64,
                    output_columns=(),
                    normalized_sort=(),
                    budget=resolve_budget("view"),
                    watcher=watcher,
                )
            except (StreamError, asyncio.CancelledError):
                pass

        task = asyncio.create_task(operation())
        watcher._operation = task
        await asyncio.wait_for(operation_started.wait(), 1)
        watcher.cancel("disconnect")
        await asyncio.wait_for(cancel_started.wait(), 1)
        allow_operation_end.set()
        try:
            await asyncio.wait_for(returned.wait(), 0.1)
            assert not returned.is_set(), (
                "target lease returned while cancel was in flight"
            )
        except TimeoutError:
            pass
        finally:
            allow_cancel.set()
            await asyncio.wait_for(watcher.wait_finished(), 2)
            await asyncio.wait_for(task, 2)
        assert returned.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize("cause", ["deadline", "shutdown"])
def test_cancel_lets_active_body_end_its_response(cause: str) -> None:
    """A deadline body sends its timeout trailer; a shutdown body, whose
    client is still connected, its 499 envelope or cancelled trailer."""

    async def scenario() -> None:
        now = datetime.now(UTC)
        watcher = RunWatcher(
            supervisor=RunSupervisor(),
            run=RunRow(uuid4(), "running", now, now + timedelta(seconds=30), "0" * 64),
            committed_monotonic=monotonic(),
            admission=AdmissionQueue(),
            assist_pool=object(),
            receive=lambda: asyncio.Future(),
        )
        query_cancelled = asyncio.Event()
        body_started = asyncio.Event()
        trailer_written = asyncio.Event()

        class Target:
            async def cancel_safe(self) -> None:
                query_cancelled.set()

        class Stream:
            async def aclose(self) -> None:
                pass

        async def write_terminal() -> None:
            pass

        watcher._write_terminal = write_terminal
        watcher.waiting()
        watcher.leased(Target())
        watcher.bind_stream(Stream())

        async def body() -> None:
            watcher.bind_operation()
            body_started.set()
            try:
                await query_cancelled.wait()
                trailer_written.set()
            finally:
                watcher.released()

        task = asyncio.create_task(body())
        await asyncio.wait_for(body_started.wait(), 1)
        watcher.cancel(cause)
        await asyncio.wait_for(watcher.wait_finished(), 1)
        await task
        assert trailer_written.is_set()

    asyncio.run(scenario())


# A disconnect has no window: its client is gone, the body is cancelled at once.
@pytest.mark.parametrize(
    ("cause", "window"),
    [
        ("deadline", "_DEADLINE_SETTLE_SECONDS"),
        ("shutdown", "_SHUTDOWN_SETTLE_SECONDS"),
        ("disconnect", None),
    ],
)
def test_cancel_cancels_body_that_does_not_settle(
    monkeypatch: pytest.MonkeyPatch, cause: str, window: str | None
) -> None:
    import sqlplus.execution.watch as watch_module

    if window is not None:
        monkeypatch.setattr(watch_module, window, 0.01)

    async def scenario() -> None:
        now = datetime.now(UTC)
        watcher = RunWatcher(
            supervisor=RunSupervisor(),
            run=RunRow(uuid4(), "running", now, now + timedelta(seconds=30), "0" * 64),
            committed_monotonic=monotonic(),
            admission=AdmissionQueue(),
            assist_pool=object(),
            receive=lambda: asyncio.Future(),
        )
        cancel_sent = asyncio.Event()
        body_started = asyncio.Event()
        terminal_written = asyncio.Event()

        class Target:
            async def cancel_safe(self) -> None:
                cancel_sent.set()

        async def write_terminal() -> None:
            terminal_written.set()

        watcher._write_terminal = write_terminal
        watcher.waiting()
        watcher.leased(Target())

        async def body() -> None:
            watcher.bind_operation()
            body_started.set()
            try:
                await asyncio.Future()
            finally:
                watcher.released()

        task = asyncio.create_task(body())
        await asyncio.wait_for(body_started.wait(), 1)
        watcher.cancel(cause)
        await asyncio.wait_for(watcher.wait_finished(), 1)
        assert cancel_sent.is_set()
        assert task.cancelled()
        assert terminal_written.is_set()

    asyncio.run(scenario())


def test_drain_goes_on_when_cleanup_outlasts_the_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run stuck in cleanup does not fail the drain: the exit and the
    lifespan cleanup go on, and the run stays running for the reaper."""
    import sqlplus.execution.watch as watch_module

    monkeypatch.setattr(watch_module, "_CANCEL_WAIT_SECONDS", 0.05)

    async def scenario() -> None:
        supervisor = RunSupervisor()
        causes: list[str] = []

        class Stuck:
            def start(self) -> None:
                pass

            def cancel(self, cause: str) -> None:
                causes.append(cause)

        assert await supervisor.reserve()
        assert await supervisor.register(Stuck())
        started = monotonic()
        await asyncio.wait_for(supervisor.drain(0.01), 1)
        assert monotonic() - started < 1
        assert causes == ["shutdown"]
        assert supervisor.draining

    asyncio.run(scenario())

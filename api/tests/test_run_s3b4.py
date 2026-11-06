"""S3b4 HTTP view execution and async run creation on PostgreSQL 16."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb
from test_execution_s3b1 import _run_create, _seed_run_fk_rows
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.execution.target import describe_query
from sqlplus.jcs import sha256_hex
from sqlplus.passwords import Passwords
from sqlplus.sqlcheck import validate_sql

PASSWORD = "s3b4-test-password"
BASE_URL = "https://testserver"


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S3B4", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url=BASE_URL, raise_server_exceptions=False
    ) as value:
        yield value


def _user(url: str, login: str, role: str = "viewer") -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _login(client: TestClient, login: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _seed_report(
    url: str,
    *,
    owner_id: int,
    viewer_id: int,
    slug: str = "s3b4-report",
    sql_text: str = "SELECT 1::integer AS id",
    parameter: bool = False,
    pii: bool = False,
    published: bool = True,
    can_view: bool = True,
    can_view_pii: bool = False,
    fingerprint: str | None = None,
) -> tuple[int, int]:
    admin = conninfo_to_dict(require_postgres())
    host = str(admin.get("host") or "localhost")
    port = int(admin.get("port") or 5432)
    password = _northwind_password()
    parameter_types = {"needle": "text"} if parameter else {}
    tokenized = validate_sql(sql_text, parameter_types)
    with psycopg.connect(
        f"postgresql://northwind_ro@{host}:{port}/northwind", password=password
    ) as target:
        descriptor = describe_query(
            target, tokenized.bind_sql, {"needle": "hit"} if parameter else {}
        )
    names = [column.name for column in descriptor.columns]
    assert names[0] == "id"
    with psycopg.connect(url) as conn:
        connection_row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload, max_concurrency) "
            "VALUES (%s, %s, %s, 'northwind', 'northwind_ro', 'env', "
            "%s, 1) RETURNING id",
            (slug, host, port, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S3B4"})),
        ).fetchone()
        assert connection_row is not None
        connection_id = int(connection_row[0])
        report_row = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (connection_id, slug, slug, owner_id),
        ).fetchone()
        assert report_row is not None
        report_id = int(report_row[0])
        revision_row = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, seal_idempotency_key, "
            "source_draft_version, sql_text, sql_hash, bind_sql, visualization, "
            "sort_contract, budget, export_budget, export_allowed, "
            "param_contract_hash, schema_fingerprint, sealed_by) "
            "VALUES (%s, 1, %s, 1, %s, %s, %s, 'table', %s, %s, %s, false, "
            "%s, %s, %s) RETURNING id",
            (
                report_id,
                slug,
                sql_text,
                hashlib.sha256(sql_text.encode()).hexdigest(),
                tokenized.bind_sql,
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
                fingerprint or descriptor.fingerprint,
                owner_id,
            ),
        ).fetchone()
        assert revision_row is not None
        revision_id = int(revision_row[0])
        for position, column in enumerate(descriptor.columns):
            conn.execute(
                "INSERT INTO revision_column (revision_id, name, pg_type, label, "
                "format, visible, sortable, is_key, is_link_trigger, sensitivity, "
                "position) VALUES (%s, %s, %s, %s, %s, true, %s, %s, false, "
                "%s, %s)",
                (
                    revision_id,
                    column.name,
                    column.pg_type,
                    f"Label {column.name}",
                    Jsonb({"kind": "plain"}),
                    position == 0,
                    position == 0,
                    "pii"
                    if column.name == "pii" and pii
                    else "secret"
                    if column.name == "secret" and pii
                    else "none",
                    position,
                ),
            )
        if parameter:
            conn.execute(
                "INSERT INTO revision_parameter (revision_id, name, pg_type, "
                "ui_type, required, position) VALUES (%s, 'needle', 'text', "
                "'text', true, 0)",
                (revision_id,),
            )
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view, can_view_pii) "
            "VALUES (%s, %s, %s, %s)",
            (report_id, viewer_id, can_view, can_view_pii),
        )
        if published:
            conn.execute(
                "UPDATE report SET published_revision_id = %s WHERE id = %s",
                (revision_id, report_id),
            )
    return connection_id, revision_id


def _records(response) -> list[dict[str, object]]:
    assert response.headers["content-type"] == "application/x-ndjson; charset=utf-8"
    return [json.loads(line) for line in response.content.splitlines()]


def test_viewer_without_connection_acl_gets_full_stream_and_status(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    headers = _login(client, "s3b4-viewer")
    response = client.post(
        "/api/v1/reports/s3b4-report/run", json={"parameters": {}}, headers=headers
    )
    assert response.status_code == 200, response.text
    records = _records(response)
    assert [record["type"] for record in records] == ["header", "row", "trailer"]
    assert records[0]["columns"][0]["label"] == "Label id"
    assert records[0]["columns"][0]["format"] == {"kind": "plain"}
    assert records[1]["values"] == [1]
    assert records[2]["completeness"] == "complete"
    trace_id = records[0]["trace_id"]
    status = client.get(f"/api/v1/runs/{trace_id}")
    assert status.status_code == 200, status.text
    assert status.json()["status"] == "succeeded"
    assert status.json()["completeness"] == "complete"
    assert status.json()["trace_id"] == trace_id
    assert status.json()["user_id"] == str(viewer_id)
    assert (
        status.json()["sql_hash"]
        == hashlib.sha256(b"SELECT 1::integer AS id").hexdigest()
    )
    assert "params_hash" not in status.json()


def test_view_takes_its_profile_under_a_connection_budget_at_export_ceilings(
    db_url: str, client: TestClient
) -> None:
    """ADMIN §3.7: the connection form accepts the export ceilings; a view
    under them keeps its profile and still takes a stricter value."""
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    connection_id, _ = _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection SET default_budget = %s WHERE id = %s",
            (
                Jsonb(
                    {
                        "row_cap": 100_000,
                        "byte_cap": 64 * 1024 * 1024,
                        "timeout_ms": 60_000,
                        "cell_cap": 1_024,
                    }
                ),
                connection_id,
            ),
        )
    headers = _login(client, "s3b4-viewer")
    response = client.post(
        "/api/v1/reports/s3b4-report/run", json={"parameters": {}}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert _records(response)[-1]["completeness"] == "complete"
    with psycopg.connect(db_url) as conn:
        row = conn.execute("SELECT budget FROM run").fetchone()
    assert row is not None
    assert (
        row[0]["row_cap"],
        row[0]["byte_cap"],
        row[0]["timeout_ms"],
        row[0]["cell_cap"],
    ) == (500, 8 * 1024 * 1024, 5_000, 1_024)


def test_run_timeout_rejects_explicit_null_and_keeps_valid_overrides(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    headers = _login(client, "s3b4-viewer")
    for body in ({"parameters": {}}, {"parameters": {}, "timeout_ms": 100}):
        response = client.post(
            "/api/v1/reports/s3b4-report/run", json=body, headers=headers
        )
        assert response.status_code == 200, response.text
        assert _records(response)[-1]["completeness"] == "complete"
    rejected = client.post(
        "/api/v1/reports/s3b4-report/run",
        json={"parameters": {}, "timeout_ms": None},
        headers=headers,
    )
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["error_class"] == "invalid_request"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM run").fetchone() == (2,)


def test_view_guard_denial_does_not_reveal_resource_or_refresh_idle(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        slug="unpublished",
        published=False,
    )
    _seed_report(
        db_url, owner_id=owner_id, viewer_id=viewer_id, slug="no-acl", can_view=False
    )
    headers = _login(client, "s3b4-viewer")
    with psycopg.connect(db_url) as conn:
        before = conn.execute(
            "SELECT last_seen_at, idle_expires_at FROM session WHERE user_id = %s",
            (viewer_id,),
        ).fetchone()
    assert before is not None
    responses = [
        client.post(
            f"/api/v1/reports/{slug}/run", json={"parameters": {}}, headers=headers
        )
        for slug in ("missing", "unpublished", "no-acl")
    ]
    assert [response.status_code for response in responses] == [403, 403, 403]
    bodies = [response.json() for response in responses]
    assert [body["error_class"] for body in bodies] == ["denied"] * 3
    assert [body["details"] for body in bodies] == [bodies[0]["details"]] * 3
    csrf = client.post("/api/v1/reports/missing/run", json={"parameters": {}})
    assert csrf.status_code == 403
    assert csrf.json()["error_class"] == "csrf"
    with psycopg.connect(db_url) as conn:
        after = conn.execute(
            "SELECT last_seen_at, idle_expires_at FROM session WHERE user_id = %s",
            (viewer_id,),
        ).fetchone()
    assert after == before
    assert client.app.state.target_pools.connect_counter.attempts == 0


def test_async_create_commits_once_and_recovers_lost_ack(db_url: str) -> None:
    from sqlplus.execution.runs import create_run_async

    with psycopg.connect(db_url) as conn:
        user_id, connection_id, revision_id, _ = _seed_run_fk_rows(conn)
    request = _run_create(user_id, connection_id, revision_id)

    class LostAck:
        def __init__(self, connection: psycopg.AsyncConnection) -> None:
            self.connection = connection
            self.info = connection.info
            self.closed = False
            self.executions = 0

        async def execute(self, query, params):
            self.executions += 1
            return await self.connection.execute(query, params)

        async def commit(self) -> None:
            await self.connection.commit()
            raise psycopg.OperationalError("lost acknowledgement")

        async def rollback(self) -> None:
            await self.connection.rollback()

    @asynccontextmanager
    async def independent():
        async with await psycopg.AsyncConnection.connect(db_url) as connection:
            yield connection

    async def exercise() -> None:
        async with await psycopg.AsyncConnection.connect(db_url) as connection:
            writer = LostAck(connection)
            row = await create_run_async(
                writer, request, recovery_connection=independent
            )
            assert row.trace_id == request.trace_id
            assert row.status == "running"
            assert writer.executions == 1
        with psycopg.connect(db_url) as observer:
            count = observer.execute(
                "SELECT count(*) FROM run WHERE trace_id = %s", (request.trace_id,)
            ).fetchone()
            assert count == (1,)

    asyncio.run(exercise())


def test_run_request_parameter_hash_and_failed_adaptation(
    db_url: str, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id WHERE :needle = 'hit'",
        parameter=True,
    )
    headers = _login(client, "s3b4-viewer")
    capsys.readouterr()
    traces = []
    for value, expected_rows in (("hit", 1), ("miss", 0)):
        response = client.post(
            "/api/v1/reports/s3b4-report/run",
            json={"parameters": {"needle": value}},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        records = _records(response)
        assert sum(record["type"] == "row" for record in records) == expected_rows
        assert records[-1]["completeness"] == (
            "complete" if expected_rows else "complete_empty"
        )
        traces.append(UUID(records[0]["trace_id"]))
    invalid = client.post(
        "/api/v1/reports/s3b4-report/run",
        json={"parameters": {"needle": 7}},
        headers=headers,
    )
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["error_class"] == "invalid_parameter"
    assert invalid.json()["details"]["name"] == "needle"
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT trace_id, params_hash, status, error_class FROM run "
            "WHERE user_id = %s ORDER BY started_at",
            (viewer_id,),
        ).fetchall()
    assert len(rows) == 3
    assert [row[1] for row in rows] == [
        sha256_hex({"needle": "hit"}),
        sha256_hex({"needle": "miss"}),
        sha256_hex({"needle": 7}),
    ]
    assert [row[2:] for row in rows] == [
        ("succeeded", None),
        ("succeeded", None),
        ("failed", "invalid_parameter"),
    ]
    assert {row[0] for row in rows} == {*traces, UUID(invalid.json()["trace_id"])}
    output = capsys.readouterr().out
    assert '"needle":"hit"' not in output
    assert '"needle":"miss"' not in output
    assert '"needle":7' not in output


def test_run_masking_and_status_owner_admin_foreign(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    pii_viewer_id = _user(db_url, "s3b4-pii-viewer")
    _user(db_url, "s3b4-foreign")
    _user(db_url, "s3b4-admin", "admin")
    sql_text = (
        "SELECT 1::integer AS id, 'private-pii'::text AS pii, "
        "'private-secret'::text AS secret"
    )
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        slug="masked",
        sql_text=sql_text,
        pii=True,
    )
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=pii_viewer_id,
        slug="unmasked",
        sql_text=sql_text,
        pii=True,
        can_view_pii=True,
    )
    headers = _login(client, "s3b4-viewer")
    masked = client.post(
        "/api/v1/reports/masked/run", json={"parameters": {}}, headers=headers
    )
    assert masked.status_code == 200, masked.text
    records = _records(masked)
    assert records[1]["values"] == [1, "***", "***"]
    assert [column["masked"] for column in records[0]["columns"]] == [False, True, True]
    trace = records[0]["trace_id"]
    _login(client, "s3b4-pii-viewer")
    unmasked = client.post(
        "/api/v1/reports/unmasked/run",
        json={"parameters": {}},
        headers={"X-CSRF-Token": client.get("/api/v1/auth/csrf").json()["csrf_token"]},
    )
    assert unmasked.status_code == 200, unmasked.text
    assert _records(unmasked)[1]["values"] == [1, "private-pii", "***"]
    _login(client, "s3b4-foreign")
    foreign = client.get(f"/api/v1/runs/{trace}")
    absent = client.get(f"/api/v1/runs/{uuid4()}")
    assert foreign.status_code == absent.status_code == 404
    assert foreign.json()["error_class"] == absent.json()["error_class"] == "not_found"
    _login(client, "s3b4-admin")
    admin = client.get(f"/api/v1/runs/{trace}")
    assert admin.status_code == 200, admin.text
    assert admin.json()["user_id"] == str(viewer_id)
    assert admin.json()["status"] == "succeeded"
    # Any role reaches the status stage, which rejects a query string before
    # the lookup: there is no 403, and 400 tells nothing about the trace.
    for target in (trace, uuid4()):
        query = client.get(f"/api/v1/runs/{target}?fields=status")
        assert query.status_code == 400, query.text
        assert query.json()["error_class"] == "invalid_request"


def test_run_rejects_strict_body_and_schema_drift(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        fingerprint="0" * 64,
    )
    headers = _login(client, "s3b4-viewer")
    for body in ({"parameters": {}, "unknown": 1}, {"parameters": {}, "offset": True}):
        response = client.post(
            "/api/v1/reports/s3b4-report/run", json=body, headers=headers
        )
        assert response.status_code == 400
        assert response.json()["error_class"] == "invalid_request"
    drift = client.post(
        "/api/v1/reports/s3b4-report/run", json={"parameters": {}}, headers=headers
    )
    assert drift.status_code == 409, drift.text
    assert drift.json()["error_class"] == "schema_drift"
    trace = drift.json()["trace_id"]
    status = client.get(f"/api/v1/runs/{trace}")
    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert status.json()["error_class"] == "schema_drift"
    assert status.json()["schema_fingerprint_seen"] not in (None, "0" * 64)


def test_run_insert_failure_never_contacts_target(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    headers = _login(client, "s3b4-viewer")
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "CREATE FUNCTION s3b4_reject_run() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'insert rejected'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER s3b4_reject_run BEFORE INSERT ON run "
            "FOR EACH ROW EXECUTE FUNCTION s3b4_reject_run()"
        )
    response = client.post(
        "/api/v1/reports/s3b4-report/run", json={"parameters": {}}, headers=headers
    )
    assert response.status_code == 503, response.text
    assert response.json()["error_class"] == "service_unavailable"
    assert client.app.state.target_pools.connect_counter.attempts == 0
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM run").fetchone() == (0,)


def test_run_assist_unavailable_never_contacts_target(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(db_url, owner_id=owner_id, viewer_id=viewer_id)
    headers = _login(client, "s3b4-viewer")
    pool = client.app.state.assist_pool
    client.app.state.assist_pool = None
    try:
        response = client.post(
            "/api/v1/reports/s3b4-report/run",
            json={"parameters": {}},
            headers=headers,
        )
    finally:
        client.app.state.assist_pool = pool
    assert response.status_code == 503, response.text
    assert response.json()["error_class"] == "service_unavailable"
    assert client.app.state.target_pools.connect_counter.attempts == 0
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM run").fetchone() == (0,)


def test_run_timeout_has_terminal_failed_status(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id FROM (SELECT pg_sleep(0.5)) AS delay",
    )
    headers = _login(client, "s3b4-viewer")
    response = client.post(
        "/api/v1/reports/s3b4-report/run",
        json={"parameters": {}, "timeout_ms": 100},
        headers=headers,
    )
    assert response.status_code in {200, 504}, response.text
    if response.status_code == 200:
        records = _records(response)
        assert records[-1]["type"] == "trailer"
        assert records[-1]["error"]["error_class"] == "timeout"
        trace = records[0]["trace_id"]
    else:
        assert response.json()["error_class"] == "timeout"
        trace = response.json()["trace_id"]
    status = client.get(f"/api/v1/runs/{trace}")
    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert status.json()["error_class"] == "timeout"


def test_asgi_disconnect_releases_stream_slots_and_target_pool(
    db_url: str,
) -> None:
    import httpx2 as httpx

    owner_id = _user(db_url, "s3b4-owner", "author")
    viewer_id = _user(db_url, "s3b4-viewer")
    connection_id, _ = _seed_report(
        db_url,
        owner_id=owner_id,
        viewer_id=viewer_id,
        sql_text="SELECT 1::integer AS id FROM (SELECT pg_sleep(2)) AS delay",
    )
    app = create_app()

    async def exercise() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE_URL
            ) as client,
        ):
            login = await client.post(
                "/api/v1/auth/login",
                json={"login": "s3b4-viewer", "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
            csrf = login.json()["csrf_token"]
            cookie = client.cookies.get("__Host-sqlplus_session")
            assert cookie is not None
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
                    (b"x-csrf-token", csrf.encode()),
                ],
                "client": ("testclient", 12345),
                "server": ("testserver", 443),
            }
            disconnected = asyncio.Event()
            header_sent = False
            first_receive = True
            messages: list[dict[str, object]] = []

            async def receive() -> dict[str, object]:
                nonlocal first_receive
                if first_receive:
                    first_receive = False
                    return {"type": "http.request", "body": body, "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, object]) -> None:
                nonlocal header_sent
                messages.append(message)
                if message["type"] == "http.response.body" and bytes(
                    message.get("body", b"")
                ).startswith(b'{"type":"header"'):
                    header_sent = True
                    disconnected.set()

            await asyncio.wait_for(app(scope, receive, send), timeout=5)
            assert header_sent, messages
            queue = app.state.admission
            registry = app.state.target_pools
            async with asyncio.timeout(5):
                async with queue._condition:
                    await queue._condition.wait_for(
                        lambda: (
                            queue._users[viewer_id] == 0
                            and queue._connections[connection_id] == 0
                        )
                    )
            assert queue._users[viewer_id] == 0
            assert queue._connections[connection_id] == 0
            entry = registry._entries[connection_id]
            assert entry.leases == 0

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

            async with asyncio.timeout(5):
                async with registry.lease(
                    connection_id, load_row, timeout_s=5
                ) as target:
                    assert (
                        target.info.transaction_status
                        == psycopg.pq.TransactionStatus.IDLE
                    )
                    assert await (await target.execute("SELECT 1")).fetchone() == (1,)

    asyncio.run(exercise())
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT status FROM run").fetchone() != ("succeeded",)

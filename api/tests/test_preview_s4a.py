"""S4a draft preview through the bounded HTTP execution contract."""

from __future__ import annotations

import json
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb
from test_authoring_s4a_create import _put_body
from test_run_s3b4 import _login, _user
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.execution import StreamError, TerminalOutcome, finish_run_async
from sqlplus.jcs import sha256_hex
from sqlplus.report_preview import PreviewCapture


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url="https://testserver", raise_server_exceptions=False
    ) as value:
        yield value


def _draft(db_url: str, client: TestClient, sql_text: str) -> tuple[dict, dict]:
    author_id = _user(db_url, "preview-author", "author")
    admin = conninfo_to_dict(require_postgres())
    host = str(admin.get("host") or "localhost")
    port = int(admin.get("port") or 5432)
    with psycopg.connect(db_url) as conn:
        row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload) VALUES ('preview', %s, %s, "
            "'northwind', 'northwind_ro', 'env', %s) RETURNING id",
            (host, port, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW"})),
        ).fetchone()
        assert row is not None
        connection_id = int(row[0])
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, can_use) "
            "VALUES (%s, %s, true)",
            (connection_id, author_id),
        )
    headers = _login(client, "preview-author")
    created = client.post(
        "/api/v1/reports",
        json={
            "connection_id": str(connection_id),
            "slug": "preview_report",
            "title": "Preview report",
            "description": "",
            "folder": "",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = _put_body(created.json())
    body["sql_text"] = sql_text
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    return saved.json(), headers


def test_preview_captures_columns_fingerprint_and_terminal_run(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(
        db_url, client, "SELECT 1::integer AS id, 'ok'::text AS note"
    )
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/x-ndjson; charset=utf-8"
    records = [json.loads(line) for line in response.content.splitlines()]
    assert [record["type"] for record in records] == ["header", "row", "trailer"]
    assert [(item["name"], item["pg_type"]) for item in records[0]["columns"]] == [
        ("id", "integer"),
        ("note", "text"),
    ]
    assert records[0]["warnings"] == []
    assert records[1]["values"] == [1, "ok"]
    assert records[2]["error"] is None
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    assert captured["version"] == draft["version"] + 1
    assert [(item["name"], item["pg_type"]) for item in captured["columns"]] == [
        ("id", "integer"),
        ("note", "text"),
    ]
    assert captured["schema_fingerprint"] == sha256_hex(
        {
            "columns": [
                {"name": "id", "pg_type": "integer"},
                {"name": "note", "pg_type": "text"},
            ]
        }
    )
    assert captured["last_preview_at"] is not None
    status = client.get(f"/api/v1/runs/{records[0]['trace_id']}").json()
    assert (status["kind"], status["status"], status["draft_id"]) == (
        "preview",
        "succeeded",
        draft["report_id"],
    )
    assert status["schema_fingerprint_seen"] == captured["schema_fingerprint"]


def test_preview_binds_parameters_and_enforces_fixed_row_cap(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(
        db_url,
        client,
        "SELECT n::integer AS id FROM generate_series(1, :limit) AS n",
    )
    body = _put_body(draft)
    body["parameters"] = [
        {
            "name": "limit",
            "pg_type": "integer",
            "ui_type": "number",
            "required": True,
            "default_value": None,
            "allowed_values": None,
            "sensitivity": "none",
            "position": 0,
        }
    ]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {"limit": 205}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[0]["page"] == {"offset": 0, "size": 200}
    assert len([record for record in records if record["type"] == "row"]) == 200
    assert records[-1]["completeness"] == "truncated"
    assert records[-1]["truncation_reasons"] == ["row_cap"]


@pytest.mark.parametrize(
    ("sql_text", "sensitivity", "warnings", "row_count"),
    [
        (
            "SELECT n::integer AS id FROM (VALUES (1), (1)) AS sample(n)",
            "none",
            ["preview.key_columns_not_unique"],
            2,
        ),
        (
            "SELECT n::integer AS id FROM (VALUES (1), (2)) AS sample(n)",
            "none",
            [],
            2,
        ),
        (
            "SELECT n::integer AS id FROM (VALUES (1), (1)) AS sample(n)",
            "pii",
            [],
            2,
        ),
        (
            "SELECT 1::integer AS id FROM generate_series(1, 2) AS n "
            "CROSS JOIN LATERAL pg_sleep(n * 0.3)",
            "none",
            [],
            2,
        ),
    ],
)
def test_preview_warns_about_duplicate_key_sample(
    db_url: str,
    client: TestClient,
    sql_text: str,
    sensitivity: str,
    warnings: list[str],
    row_count: int,
) -> None:
    draft, headers = _draft(db_url, client, sql_text)
    body = _put_body(draft)
    body["columns"] = [
        {
            "name": "id",
            "pg_type": "integer",
            "label": "ID",
            "format": None,
            "visible": True,
            "sortable": True,
            "is_key": True,
            "is_link_trigger": False,
            "sensitivity": sensitivity,
            "position": 0,
        }
    ]
    body["sort_contract"] = [
        {"column": "id", "direction": "asc", "nulls": "last", "tie_breaker": True}
    ]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text

    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[0]["warnings"] == warnings
    assert records[-1]["error"] is None
    assert len([record for record in records if record["type"] == "row"]) == row_count


@pytest.mark.parametrize(
    ("pairs", "warnings"),
    [
        ("(1, 1), (1, 2)", []),
        ("(1, 1), (1, 1)", ["preview.key_columns_not_unique"]),
    ],
)
def test_preview_checks_compound_key_tuples(
    db_url: str, client: TestClient, pairs: str, warnings: list[str]
) -> None:
    draft, headers = _draft(
        db_url,
        client,
        f"SELECT a::integer AS first, b::integer AS second "
        f"FROM (VALUES {pairs}) AS sample(a, b)",
    )
    body = _put_body(draft)
    first = {
        "name": "first",
        "pg_type": "integer",
        "label": "First",
        "format": None,
        "visible": True,
        "sortable": True,
        "is_key": True,
        "is_link_trigger": False,
        "sensitivity": "none",
        "position": 0,
    }
    body["columns"] = [
        first,
        {**first, "name": "second", "label": "Second", "position": 1},
    ]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text

    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[0]["warnings"] == warnings
    assert records[-1]["error"] is None


@pytest.mark.parametrize("missing_grant", ["connection", "report"])
def test_preview_rejects_missing_right_before_target(
    db_url: str, client: TestClient, missing_grant: str
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    with psycopg.connect(db_url) as conn:
        if missing_grant == "connection":
            conn.execute(
                "UPDATE connection_acl SET can_use = false WHERE connection_id = %s",
                (int(draft["connection_id"]),),
            )
        else:
            conn.execute(
                "UPDATE report_acl SET can_edit = false WHERE report_id = %s",
                (int(draft["report_id"]),),
            )
    attempts = client.app.state.target_pools.connect_counter.attempts
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 403, response.text
    assert response.json()["error_class"] == "denied"
    assert client.app.state.target_pools.connect_counter.attempts == attempts
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM run").fetchone() == (0,)


def test_preview_takes_its_profile_under_a_looser_draft_or_connection_budget(
    db_url: str, client: TestClient
) -> None:
    """AUTHORING §11, ADMIN §3.7: a draft `row_cap` of 201..500 or a `byte_cap`
    above 2 MiB is valid for view, and a connection budget may reach the export
    ceilings; Preview then runs under its own profile instead of HTTP 400."""
    draft, headers = _draft(
        db_url, client, "SELECT n::integer AS id FROM generate_series(1, 205) AS n"
    )
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection SET default_budget = %s WHERE name = 'preview'",
            (Jsonb({"row_cap": 100_000, "byte_cap": 64 * 1024 * 1024}),),
        )
    body = _put_body(draft)
    body["budget"] = {"row_cap": 300, "byte_cap": 4 * 1024 * 1024}
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[0]["page"] == {"offset": 0, "size": 200}
    assert len([record for record in records if record["type"] == "row"]) == 200
    assert records[-1]["truncation_reasons"] == ["row_cap"]
    with psycopg.connect(db_url) as conn:
        row = conn.execute("SELECT budget FROM run WHERE kind = 'preview'").fetchone()
    assert row is not None
    assert (row[0]["row_cap"], row[0]["byte_cap"]) == (200, 2 * 1024 * 1024)


def test_preview_rejects_duplicate_alias_and_stale_version(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(
        db_url, client, "SELECT 1::integer AS repeated, 2::integer AS repeated"
    )
    path = "/api/v1/reports/preview_report/preview"
    duplicate = client.post(
        path, json={"version": draft["version"], "parameters": {}}, headers=headers
    )
    assert duplicate.status_code == 422, duplicate.text
    assert duplicate.json()["error_class"] == "sql_rejected"
    assert duplicate.json()["details"]["column_name"] == "repeated"
    stale = client.post(
        path, json={"version": draft["version"] - 1, "parameters": {}}, headers=headers
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error_class"] == "draft_conflict"
    assert client.get("/api/v1/reports/preview_report/draft").json() == draft
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT status, error_class FROM run ORDER BY started_at"
        ).fetchall()
    assert rows == [("failed", "sql_rejected"), ("failed", "draft_conflict")]


def test_preview_failure_after_descriptor_does_not_capture_columns(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")

    async def fail_cursor(*_args, **_kwargs):
        raise StreamError("timeout")

    monkeypatch.setattr("sqlplus.execution.stream.open_data_cursor_async", fail_cursor)
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 504, response.text
    assert response.json()["error_class"] == "timeout"
    assert client.get("/api/v1/reports/preview_report/draft").json() == draft
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT status, error_class FROM run").fetchone() == (
            "failed",
            "timeout",
        )


def test_preview_preserves_column_metadata_and_masks_pii(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 'private-value'::text AS pii")
    body = _put_body(draft)
    body["columns"] = [
        {
            "name": "pii",
            "pg_type": "text",
            "label": "Private field",
            "format": {"kind": "plain"},
            "visible": True,
            "sortable": False,
            "is_key": False,
            "is_link_trigger": False,
            "sensitivity": "pii",
            "position": 0,
        }
    ]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_view_pii = false WHERE report_id = %s",
            (int(draft["report_id"]),),
        )
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert b"private-value" not in response.content
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[0]["columns"][0]["masked"] is True
    assert records[0]["columns"][0]["label"] == "Private field"
    assert records[1]["values"] == ["***"]
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    assert captured["columns"][0]["sensitivity"] == "pii"
    assert captured["columns"][0]["format"] == {"kind": "plain"}


@pytest.mark.parametrize(
    ("changed_sql", "mapping_source"),
    [
        ("SELECT 'new'::text AS extra", "id"),
        ("SELECT 1::integer AS id", "extra"),
    ],
)
def test_preview_keeps_valid_links_while_capturing_new_columns(
    db_url: str, client: TestClient, changed_sql: str, mapping_source: str
) -> None:
    draft, headers = _draft(
        db_url, client, "SELECT 1::integer AS id, 'new'::text AS extra"
    )
    with psycopg.connect(db_url) as conn:
        target = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "SELECT connection_id, 'preview_target', 'Target', owner_id "
            "FROM report WHERE id = %s RETURNING id",
            (int(draft["report_id"]),),
        ).fetchone()
        assert target is not None
        # A link names only a target its author sees.
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_edit) "
            "VALUES (%s, %s, true)",
            (target[0], int(draft["updated_by"])),
        )
    body = _put_body(draft)
    body["columns"] = [
        {
            "name": "id",
            "pg_type": "integer",
            "label": "ID",
            "format": None,
            "visible": True,
            "sortable": True,
            "is_key": True,
            "is_link_trigger": True,
            "sensitivity": "none",
            "position": 0,
        }
    ]
    body["links"] = [
        {
            "trigger_column": "id",
            "target_report_id": str(target[0]),
            "target_param_contract_hash": "0" * 64,
            "mapping": {"needle": "id"},
            "label": "Open",
            "mode": "navigate",
        }
    ]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": saved.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    assert [column["name"] for column in captured["columns"]] == ["id", "extra"]
    assert captured["columns"][0]["is_link_trigger"] is True
    assert captured["links"] == saved.json()["links"]

    changed_body = _put_body(captured)
    changed_body["sql_text"] = changed_sql
    changed_body["links"] = [
        {key: value for key, value in link.items() if key != "link_id"}
        for link in captured["links"]
    ]
    changed_body["links"][0]["mapping"] = {"needle": mapping_source}
    changed = client.put(
        "/api/v1/reports/preview_report/draft", json=changed_body, headers=headers
    )
    assert changed.status_code == 200, changed.text
    rejected = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": changed.json()["version"], "parameters": {}},
        headers=headers,
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error_class"] == "sql_rejected"
    assert rejected.json()["details"]["message_key"] == "invalid_link_source"
    assert client.get("/api/v1/reports/preview_report/draft").json() == changed.json()


def test_preview_version_change_after_header_has_error_trailer(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    original = PreviewCapture.finish_success

    async def concurrent_put(self, connection, trace_id, outcome):
        async with self.assist_pool.connection() as other:
            await other.execute(
                "UPDATE report_draft SET version = version + 1 WHERE report_id = %s",
                (self.draft_id,),
            )
            await other.commit()
        return await original(self, connection, trace_id, outcome)

    monkeypatch.setattr(PreviewCapture, "finish_success", concurrent_put)
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert [record["type"] for record in records] == ["header", "row", "trailer"]
    assert records[-1]["error"]["error_class"] == "draft_conflict"
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    assert captured["version"] == draft["version"] + 1
    assert captured["columns"] == []
    assert captured["schema_fingerprint"] is None
    status = client.get(f"/api/v1/runs/{records[0]['trace_id']}").json()
    assert (status["status"], status["error_class"]) == ("failed", "draft_conflict")


def test_preview_lost_terminal_cas_rolls_back_metadata(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    original = PreviewCapture.finish_success

    async def reaper_wins(self, connection, trace_id, outcome):
        async with self.assist_pool.connection() as other:
            result = await finish_run_async(
                other, trace_id, TerminalOutcome("aborted", None, "deadline_reaper")
            )
            assert result is not None
        return await original(self, connection, trace_id, outcome)

    monkeypatch.setattr(PreviewCapture, "finish_success", reaper_wins)
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    records = [json.loads(line) for line in response.content.splitlines()]
    assert records[-1]["error"]["error_class"] == "deadline_reaper"
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    assert captured == draft
    status = client.get(f"/api/v1/runs/{records[0]['trace_id']}").json()
    assert (status["status"], status["error_class"]) == (
        "aborted",
        "deadline_reaper",
    )

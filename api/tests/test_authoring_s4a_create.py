"""S4a report creation and owner draft access through the HTTP contract."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb

from sqlplus.app import create_app
from sqlplus.passwords import Passwords

PASSWORD = "s4a-create-password"


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="https://testserver") as value:
        yield value


def _user(url: str, login: str, role: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _connection(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username, secret_provider, "
            "secret_payload) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (
                "s4a-create",
                "db.example.test",
                "target",
                "target_user",
                "env",
                Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S4A"}),
            ),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _allow_connection(url: str, connection_id: int, user_id: int) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, can_use) "
            "VALUES (%s, %s, true)",
            (connection_id, user_id),
        )


def _login(client: TestClient, login: str) -> str:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


def _create_body(connection_id: int, *, slug: str = "Sales_2026") -> dict[str, str]:
    return {
        "connection_id": str(connection_id),
        "slug": slug,
        "title": "Sales 2026",
        "description": "Monthly figures",
        "folder": "Finance",
    }


def test_create_report_is_atomic_and_owner_can_read_draft(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s4a-owner", "author")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, author_id)
    csrf = _login(client, "s4a-owner")
    response = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id),
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert response.headers["Location"] == "/api/v1/reports/Sales_2026/draft"
    assert draft["report_id"].isdigit()
    assert draft["connection_id"] == str(connection_id)
    assert draft["slug"] == "Sales_2026"
    assert draft["version"] == 1
    assert draft["sql_text"] == ""
    assert draft["visualization"] == "table"
    assert draft["chart_config"] is None
    assert draft["sort_contract"] is None
    assert draft["budget"] == draft["export_budget"] == {}
    assert draft["export_allowed"] is False
    assert draft["base_revision_id"] is None
    assert draft["schema_fingerprint"] is None
    assert draft["last_preview_at"] is None
    assert draft["updated_by"] == str(author_id)
    assert draft["updated_at"].endswith("Z")
    assert draft["parameters"] == draft["columns"] == draft["links"] == []

    read = client.get("/api/v1/reports/sales_2026/draft")
    assert read.status_code == 200, read.text
    assert read.json() == draft

    with psycopg.connect(db_url) as conn:
        row = conn.execute(
            "SELECT r.owner_id, r.connection_id, d.version, d.updated_by, "
            "a.can_view, a.can_view_pii, a.can_export, a.can_edit, "
            "a.can_publish, a.can_manage_acl "
            "FROM report r JOIN report_draft d ON d.report_id = r.id "
            "JOIN report_acl a ON a.report_id = r.id AND a.user_id = r.owner_id "
            "WHERE r.id = %s",
            (int(draft["report_id"]),),
        ).fetchone()
    assert row == (
        author_id,
        connection_id,
        1,
        author_id,
        True,
        True,
        True,
        True,
        True,
        True,
    )

    duplicate = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="sales_2026"),
        headers={"X-CSRF-Token": csrf},
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error_class"] == "conflict"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM report").fetchone() == (1,)

        target = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (connection_id, "target", "Target", author_id),
        ).fetchone()
        assert target is not None
        conn.execute(
            "INSERT INTO draft_parameter (draft_id, name, pg_type, ui_type, "
            "required, default_value, allowed_values, position) "
            "VALUES (%s, %s, %s, %s, true, %s, %s, 0)",
            (
                int(draft["report_id"]),
                "month",
                "integer",
                "number",
                Jsonb(1),
                Jsonb([1, 2]),
            ),
        )
        conn.execute(
            "INSERT INTO draft_column (draft_id, name, pg_type, label, format, "
            "sortable, is_key, is_link_trigger, position) "
            "VALUES (%s, %s, %s, %s, %s, true, true, true, 0)",
            (int(draft["report_id"]), "key", "text", "Key", Jsonb({"kind": "text"})),
        )
        conn.execute(
            "INSERT INTO draft_link (draft_id, trigger_column, target_report_id, "
            "target_param_contract_hash, mapping, label) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                int(draft["report_id"]),
                "key",
                int(target[0]),
                "0" * 64,
                Jsonb({"month": "key"}),
                "Open target",
            ),
        )
    populated = client.get("/api/v1/reports/Sales_2026/draft")
    assert populated.status_code == 200, populated.text
    loaded = populated.json()
    assert loaded["parameters"] == [
        {
            "name": "month",
            "pg_type": "integer",
            "ui_type": "number",
            "required": True,
            "default_value": 1,
            "allowed_values": [1, 2],
            "sensitivity": "none",
            "position": 0,
        }
    ]
    assert loaded["columns"] == [
        {
            "name": "key",
            "pg_type": "text",
            "label": "Key",
            "format": {"kind": "text"},
            "visible": True,
            "sortable": True,
            "is_key": True,
            "is_link_trigger": True,
            "sensitivity": "none",
            "position": 0,
        }
    ]
    assert loaded["links"] == [
        {
            "link_id": loaded["links"][0]["link_id"],
            "trigger_column": "key",
            "target_report_id": str(target[0]),
            "target_param_contract_hash": "0" * 64,
            "mapping": {"month": "key"},
            "label": "Open target",
            "mode": "navigate",
        }
    ]
    assert loaded["links"][0]["link_id"].isdigit()


def test_create_and_draft_guards_do_not_grant_role_based_access(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s4a-guard-owner", "author")
    other_id = _user(db_url, "s4a-guard-other", "author")
    viewer_id = _user(db_url, "s4a-guard-viewer", "viewer")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, owner_id)
    _allow_connection(db_url, connection_id, viewer_id)
    body = _create_body(connection_id, slug="guarded")

    assert client.post("/api/v1/reports", json=body).status_code == 401
    owner_csrf = _login(client, "s4a-guard-owner")
    missing_csrf = client.post("/api/v1/reports", json=body)
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["error_class"] == "csrf"
    created = client.post(
        "/api/v1/reports", json=body, headers={"X-CSRF-Token": owner_csrf}
    )
    assert created.status_code == 201, created.text

    other_csrf = _login(client, "s4a-guard-other")
    denied_create = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="no-connection-acl"),
        headers={"X-CSRF-Token": other_csrf},
    )
    assert denied_create.status_code == 403
    assert denied_create.json()["error_class"] == "denied"
    denied_draft = client.get("/api/v1/reports/guarded/draft")
    assert denied_draft.status_code == 403
    assert denied_draft.json()["error_class"] == "denied"

    viewer_csrf = _login(client, "s4a-guard-viewer")
    role_denied = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="viewer-cannot-create"),
        headers={"X-CSRF-Token": viewer_csrf},
    )
    assert role_denied.status_code == 403
    assert role_denied.json()["error_class"] == "denied"
    assert client.get("/api/v1/reports/guarded/draft").status_code == 403
    assert client.app.state.target_pools.connect_counter.attempts == 0
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM report").fetchone() == (1,)
        assert conn.execute(
            "SELECT count(*) FROM report_acl WHERE user_id = %s", (other_id,)
        ).fetchone() == (0,)


def test_create_rejects_invalid_wire_fields(db_url: str, client: TestClient) -> None:
    author_id = _user(db_url, "s4a-invalid", "author")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, author_id)
    csrf = _login(client, "s4a-invalid")
    for change in (
        {"slug": "bad slug"},
        {"title": "  "},
        {"connection_id": connection_id},
        {"folder": "x" * 513},
        {"unknown": "field"},
    ):
        response = client.post(
            "/api/v1/reports",
            json={**_create_body(connection_id), **change},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 400, response.text
        assert response.json()["error_class"] == "invalid_request"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM report").fetchone() == (0,)


def test_report_view_guards_draft_and_projects_published_revision(
    db_url: str, client: TestClient
) -> None:
    owner_id = _user(db_url, "s4a-view-owner", "author")
    _user(db_url, "s4a-view-other", "author")
    viewer_id = _user(db_url, "s4a-view-viewer", "viewer")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, owner_id)
    assert client.get("/api/v1/reports/metadata").status_code == 401
    csrf = _login(client, "s4a-view-owner")
    created = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="metadata"),
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    report_id = int(created.json()["report_id"])

    draft_response = client.get("/api/v1/reports/METADATA")
    assert draft_response.status_code == 200, draft_response.text
    draft_view = draft_response.json()
    assert draft_view["revision"] is None
    assert draft_view["report"] == {
        "report_id": str(report_id),
        "slug": "metadata",
        "title": "Sales 2026",
        "description": "Monthly figures",
        "folder": "Finance",
        "owner_id": str(owner_id),
        "status": "draft",
        "published_revision_id": None,
        "schema_drift": False,
        "capabilities": {
            "can_view": True,
            "can_view_pii": True,
            "can_export": True,
            "can_edit": True,
            "can_publish": True,
            "can_manage_acl": True,
        },
        "created_at": draft_view["report"]["created_at"],
    }
    assert draft_view["report"]["created_at"].endswith("Z")

    _login(client, "s4a-view-other")
    denied = client.get("/api/v1/reports/metadata")
    assert denied.status_code == 403
    assert denied.json()["error_class"] == "denied"
    # An author learns that a slug is taken from create anyway.
    assert client.get("/api/v1/reports/missing").status_code == 404
    _login(client, "s4a-view-viewer")
    unpublished = client.get("/api/v1/reports/metadata")
    assert unpublished.status_code == 403
    # Review 2026-10-24, finding 7: a viewer cannot tell an unknown slug from
    # a report it may not open, the same as on run.
    missing = client.get("/api/v1/reports/missing")
    assert missing.status_code == 403
    assert {**missing.json(), "trace_id": None} == {
        **unpublished.json(),
        "trace_id": None,
    }

    with psycopg.connect(db_url) as conn:
        revision = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, seal_idempotency_key, "
            "source_draft_version, sql_text, sql_hash, bind_sql, visualization, "
            "sort_contract, budget, export_budget, export_allowed, "
            "param_contract_hash, schema_fingerprint, sealed_by) "
            "VALUES (%s, 1, 'metadata-seal', 1, 'SELECT 1 AS answer', %s, "
            "'SELECT 1 AS answer', 'table', %s, %s, %s, false, %s, %s, %s) "
            "RETURNING id",
            (
                report_id,
                "b" * 64,
                Jsonb(
                    [
                        {
                            "column": "answer",
                            "direction": "asc",
                            "nulls": "last",
                            "tie_breaker": True,
                        }
                    ]
                ),
                Jsonb({}),
                Jsonb({}),
                "c" * 64,
                "a" * 64,
                owner_id,
            ),
        ).fetchone()
        assert revision is not None
        revision_id = int(revision[0])
        conn.execute(
            "INSERT INTO revision_column (revision_id, name, pg_type, label, "
            "visible, sortable, is_key, is_link_trigger, sensitivity, position) "
            "VALUES (%s, 'answer', 'integer', 'Answer', true, true, true, "
            "false, 'none', 0)",
            (revision_id,),
        )
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, default_value, position) VALUES (%s, 'region', 'text', "
            "'text', false, %s, 0)",
            (revision_id, Jsonb("all")),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (revision_id, report_id),
        )

    # Published without can_view: the same refusal as an unknown slug.
    no_view = client.get("/api/v1/reports/metadata")
    assert {**no_view.json(), "trace_id": None} == {
        **missing.json(),
        "trace_id": None,
    }
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view) "
            "VALUES (%s, %s, true)",
            (report_id, viewer_id),
        )

    published_response = client.get("/api/v1/reports/metadata")
    assert published_response.status_code == 200, published_response.text
    published = published_response.json()
    assert published["report"]["status"] == "published"
    assert published["report"]["published_revision_id"] == str(revision_id)
    assert published["report"]["capabilities"] == {
        "can_view": True,
        "can_view_pii": False,
        "can_export": False,
        "can_edit": False,
        "can_publish": False,
        "can_manage_acl": False,
    }
    revision_view = published["revision"]
    assert set(revision_view) == {
        "revision_id",
        "revision_no",
        "visualization",
        "chart_config",
        "sort_contract",
        "budget",
        "export_budget",
        "export_allowed",
        "param_contract_hash",
        "schema_fingerprint",
        "sealed_at",
        "parameters",
        "columns",
    }
    assert revision_view["revision_id"] == str(revision_id)
    assert revision_view["revision_no"] == 1
    assert revision_view["parameters"][0]["default_value"] == "all"
    assert revision_view["columns"][0]["name"] == "answer"
    assert "sql_text" not in published_response.text
    assert "bind_sql" not in published_response.text

    for trace_id, started_at, status, completeness, error_class, seen in (
        (
            "00000000-0000-4000-8000-000000000001",
            "2026-01-01",
            "failed",
            None,
            "schema_drift",
            "d" * 64,
        ),
        (
            "00000000-0000-4000-8000-000000000002",
            "2026-01-02",
            "succeeded",
            "complete",
            None,
            "a" * 64,
        ),
    ):
        with psycopg.connect(db_url) as conn:
            conn.execute(
                "INSERT INTO run (trace_id, user_id, revision_id, connection_id, "
                "kind, params_hash, budget, status, completeness, started_at, "
                "deadline_at, finished_at, error_class, sql_hash, "
                "schema_fingerprint_seen) VALUES (%s, %s, %s, %s, 'view', %s, "
                "%s, %s, %s, %s::timestamptz, %s::timestamptz + interval '1 hour', "
                "%s::timestamptz + interval '1 minute', %s, %s, %s)",
                (
                    trace_id,
                    viewer_id,
                    revision_id,
                    connection_id,
                    "e" * 64,
                    Jsonb({}),
                    status,
                    completeness,
                    started_at,
                    started_at,
                    started_at,
                    error_class,
                    "b" * 64,
                    seen,
                ),
            )
        drift = client.get("/api/v1/reports/metadata")
        assert drift.status_code == 200, drift.text
        assert drift.json()["report"]["schema_drift"] is (status == "failed")

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO publication_event (report_id, revision_id, action, "
            "actor_id, idempotency_key) VALUES (%s, %s, 'retire', %s, %s)",
            (report_id, revision_id, owner_id, "metadata-retire"),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s",
            (report_id,),
        )
    assert client.get("/api/v1/reports/metadata").status_code == 403
    _login(client, "s4a-view-owner")
    retired = client.get("/api/v1/reports/metadata")
    assert retired.status_code == 200, retired.text
    assert retired.json()["report"]["status"] == "retired"
    assert retired.json()["report"]["schema_drift"] is False
    assert retired.json()["revision"] is None
    assert client.app.state.target_pools.connect_counter.attempts == 0


def test_report_catalog_filters_acl_status_and_signed_cursor(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s4a-list-author", "author")
    other_id = _user(db_url, "s4a-list-other", "author")
    viewer_id = _user(db_url, "s4a-list-viewer", "viewer")
    connection_id = _connection(db_url)
    specs = (
        ("r_alpha", "Alpha", "Finance", "published", author_id, "normal"),
        ("r_beta", "beta", "Finance", "published", author_id, "50% growth"),
        ("r_gamma", "Gamma", "Finance", "draft", author_id, "normal"),
        ("r_delta", "Delta", "Ops", "retired", author_id, "normal"),
        ("r_hidden", "Hidden", "Finance", "published", other_id, "secret"),
    )
    with psycopg.connect(db_url) as conn:
        for slug, title, folder, status, owner_id, description in specs:
            report = conn.execute(
                "INSERT INTO report (connection_id, slug, title, description, "
                "folder, owner_id) VALUES (%s, %s, %s, %s, %s, %s) "
                "RETURNING id",
                (connection_id, slug, title, description, folder, owner_id),
            ).fetchone()
            assert report is not None
            report_id = int(report[0])
            conn.execute(
                "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
                (report_id, owner_id),
            )
            conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_edit) "
                "VALUES (%s, %s, true)",
                (report_id, owner_id),
            )
            if slug in {"r_alpha", "r_beta", "r_gamma", "r_delta"}:
                conn.execute(
                    "INSERT INTO report_acl (report_id, user_id, can_view) "
                    "VALUES (%s, %s, true)",
                    (report_id, viewer_id),
                )
            if status == "draft":
                continue
            revision = conn.execute(
                "INSERT INTO report_revision (report_id, revision_no, "
                "seal_idempotency_key, source_draft_version, sql_text, "
                "sql_hash, bind_sql, visualization, sort_contract, budget, "
                "export_budget, export_allowed, param_contract_hash, "
                "schema_fingerprint, sealed_by) VALUES (%s, 1, %s, 1, "
                "'SELECT 1 AS id', %s, 'SELECT 1 AS id', 'table', %s, "
                "%s, %s, false, %s, %s, %s) RETURNING id",
                (
                    report_id,
                    slug,
                    "b" * 64,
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
                    "c" * 64,
                    "a" * 64,
                    owner_id,
                ),
            ).fetchone()
            assert revision is not None
            if status == "published":
                conn.execute(
                    "UPDATE report SET published_revision_id = %s WHERE id = %s",
                    (revision[0], report_id),
                )
            else:
                conn.execute(
                    "INSERT INTO publication_event (report_id, revision_id, "
                    "action, actor_id, idempotency_key) "
                    "VALUES (%s, %s, 'retire', %s, %s)",
                    (report_id, revision[0], owner_id, slug),
                )

    assert client.get("/api/v1/reports").status_code == 401
    _login(client, "s4a-list-viewer")
    viewer = client.get("/api/v1/reports")
    assert viewer.status_code == 200, viewer.text
    assert [card["slug"] for card in viewer.json()["items"]] == ["r_alpha", "r_beta"]
    assert all(card["status"] == "published" for card in viewer.json()["items"])
    assert client.get("/api/v1/reports", params={"search": "Hidden"}).json() == {
        "items": [],
        "next_cursor": None,
    }
    assert (
        client.get("/api/v1/reports", params={"status": "draft"}).json()["items"] == []
    )
    assert (
        client.get("/api/v1/reports", params={"status": "retired"}).json()["items"]
        == []
    )

    _login(client, "s4a-list-author")
    slugs: list[str] = []
    cursor = None
    for _ in range(5):
        params = {"limit": "1"}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get("/api/v1/reports", params=params)
        assert page.status_code == 200, page.text
        cards = page.json()["items"]
        assert len(cards) == 1
        assert set(cards[0]) == {
            "report_id",
            "slug",
            "title",
            "description",
            "folder",
            "owner_id",
            "status",
            "published_revision_id",
            "schema_drift",
            "capabilities",
            "created_at",
        }
        slugs.append(cards[0]["slug"])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break
    else:
        pytest.fail("catalog cursor did not terminate")
    assert slugs == ["r_alpha", "r_beta", "r_gamma", "r_delta"]
    assert [
        card["slug"]
        for card in client.get("/api/v1/reports", params={"folder": "finance"}).json()[
            "items"
        ]
    ] == ["r_alpha", "r_beta", "r_gamma"]
    assert [
        card["slug"]
        for card in client.get("/api/v1/reports", params={"status": "retired"}).json()[
            "items"
        ]
    ] == ["r_delta"]
    assert [
        card["slug"]
        for card in client.get("/api/v1/reports", params={"search": "%"}).json()[
            "items"
        ]
    ] == ["r_beta"]
    first = client.get("/api/v1/reports", params={"limit": "1"}).json()
    for params in (
        {"cursor": first["next_cursor"], "status": "draft"},
        {"cursor": str(first["next_cursor"]) + "x"},
        {"status": "unknown"},
        {"search": ""},
        {"limit": "0"},
        {"unknown": "1"},
        [("folder", "Finance"), ("folder", "Ops")],
    ):
        invalid = client.get("/api/v1/reports", params=params)
        assert invalid.status_code == 400, invalid.text
    assert client.app.state.target_pools.connect_counter.attempts == 0


def _put_body(draft: dict[str, object]) -> dict[str, object]:
    return {
        key: draft[key]
        for key in (
            "version",
            "sql_text",
            "visualization",
            "chart_config",
            "sort_contract",
            "budget",
            "export_budget",
            "export_allowed",
            "parameters",
            "columns",
            "links",
        )
    }


def test_save_draft_replaces_children_and_checks_version_and_rights(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s4a-save-owner", "author")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, author_id)
    csrf = _login(client, "s4a-save-owner")
    created = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="save_draft"),
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    with psycopg.connect(db_url) as conn:
        target = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "VALUES (%s, 'save_target', 'Target', %s) RETURNING id",
            (connection_id, author_id),
        ).fetchone()
        assert target is not None
        # A link names only a target its author sees.
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_edit) "
            "VALUES (%s, %s, true)",
            (target[0], author_id),
        )
    body = _put_body(draft)
    body.update(
        sql_text="SELECT :month AS id\r\n",
        sort_contract=[
            {"column": "id", "direction": "asc", "nulls": "last", "tie_breaker": True}
        ],
        budget={"row_cap": 100},
        export_budget={"row_cap": 1000},
        parameters=[
            {
                "name": "month",
                "pg_type": "integer",
                "ui_type": "number",
                "required": False,
                "default_value": 1,
                "allowed_values": [1, 2],
                "sensitivity": "none",
                "position": 0,
            }
        ],
        columns=[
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
        ],
        links=[
            {
                "trigger_column": "id",
                "target_report_id": str(target[0]),
                "target_param_contract_hash": "0" * 64,
                "mapping": {"month": "id"},
                "label": "Open target",
                "mode": "navigate",
            }
        ],
    )
    url = "/api/v1/reports/save_draft/draft"
    headers = {"X-CSRF-Token": csrf}
    saved = client.put(url, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 2
    assert saved.json()["sql_text"] == "SELECT :month AS id\n"
    assert saved.json()["parameters"] == body["parameters"]
    assert saved.json()["columns"] == body["columns"]
    assert len(saved.json()["links"]) == 1
    assert saved.json()["links"][0]["link_id"].isdigit()
    assert client.get(url).json() == saved.json()

    stale = dict(body, sql_text="SELECT 999")
    conflict = client.put(url, json=stale, headers=headers)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error_class"] == "conflict"
    assert client.get(url).json() == saved.json()

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_draft SET last_preview_at = clock_timestamp(), "
            "schema_fingerprint = %s WHERE report_id = %s",
            ("a" * 64, int(draft["report_id"])),
        )
    presentation = _put_body(saved.json())
    presentation["links"] = body["links"]
    presentation["columns"] = [dict(body["columns"][0], label="Identifier")]
    relabeled = client.put(url, json=presentation, headers=headers)
    assert relabeled.status_code == 200, relabeled.text
    assert relabeled.json()["version"] == 3
    assert relabeled.json()["schema_fingerprint"] == "a" * 64
    assert relabeled.json()["last_preview_at"] is not None

    invalid = _put_body(relabeled.json())
    invalid["links"] = [dict(body["links"][0], mapping={"month": "missing"})]
    rejected = client.put(url, json=invalid, headers=headers)
    assert rejected.status_code == 400, rejected.text
    assert client.get(url).json() == relabeled.json()
    invalid_type = _put_body(relabeled.json())
    invalid_type["columns"] = [dict(body["columns"][0], pg_type="mystery")]
    invalid_type["links"] = body["links"]
    assert client.put(url, json=invalid_type, headers=headers).status_code == 400
    missing_target = _put_body(relabeled.json())
    missing_target["links"] = [
        dict(body["links"][0], target_report_id="9223372036854775807")
    ]
    assert client.put(url, json=missing_target, headers=headers).status_code == 400
    assert client.get(url).json() == relabeled.json()

    parameter_change = _put_body(relabeled.json())
    parameter_change["links"] = body["links"]
    parameter_change["parameters"] = [dict(body["parameters"][0], default_value=2)]
    changed = client.put(url, json=parameter_change, headers=headers)
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 4
    assert changed.json()["schema_fingerprint"] is None
    assert changed.json()["last_preview_at"] is None

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, author_id),
        )
    denied = client.put(url, json=_put_body(changed.json()), headers=headers)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"
    assert client.app.state.target_pools.connect_counter.attempts == 0


def test_parallel_draft_saves_have_one_winner_and_guard_precedes_body(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s4a-parallel-owner", "author")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, author_id)
    csrf = _login(client, "s4a-parallel-owner")
    created = client.post(
        "/api/v1/reports",
        json=_create_body(connection_id, slug="parallel_draft"),
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    url = "/api/v1/reports/parallel_draft/draft"
    initial = _put_body(created.json())
    assert client.put(url, json=initial).json()["error_class"] == "csrf"
    assert client.get(url).json()["version"] == 1
    headers = {"X-CSRF-Token": csrf}

    def save(sql_text: str) -> tuple[int, dict[str, object]]:
        response = client.put(
            url, json=dict(initial, sql_text=sql_text), headers=headers
        )
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, ("SELECT 1", "SELECT 2")))
    assert sorted(status for status, _ in results) == [200, 409]
    winner = next(body for status, body in results if status == 200)
    assert (
        next(body for status, body in results if status == 409)["error_class"]
        == "conflict"
    )
    assert client.get(url).json() == winner
    assert winner["version"] == 2
    assert winner["sql_text"] in {"SELECT 1", "SELECT 2"}

    invalid = dict(_put_body(winner), unexpected=True)
    assert client.put(url, json=invalid, headers=headers).status_code == 400
    invalid_budget = dict(_put_body(winner), budget={"row_cap": 501})
    assert client.put(url, json=invalid_budget, headers=headers).status_code == 400
    assert client.get(url).json() == winner
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = false WHERE report_id = %s "
            "AND user_id = %s",
            (int(winner["report_id"]), author_id),
        )
    denied = client.put(url, json=_put_body(winner), headers=headers)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"
    assert client.app.state.target_pools.connect_counter.attempts == 0

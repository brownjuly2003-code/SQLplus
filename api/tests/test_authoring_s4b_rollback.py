"""Restore a sealed revision into the draft without changing publication."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_authoring_s4a_create import _put_body
from test_authoring_s4b_publish import _insert_revision
from test_authoring_s4b_seal import _ready_draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.jcs import sha256_hex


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


def test_rollback_restores_snapshot_and_keeps_publication(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    connection_id = int(draft["connection_id"])
    seal = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"]},
        headers=dict(headers, **{"Idempotency-Key": "rollback-seal"}),
    )
    assert seal.status_code == 201, seal.text
    revision = seal.json()
    revision_id = revision["revision_id"]
    published = client.post(
        "/api/v1/reports/preview_report/publish",
        json={"revision_id": revision_id},
        headers=dict(headers, **{"Idempotency-Key": "rollback-publish"}),
    )
    assert published.status_code == 200, published.text

    modified = _put_body(draft)
    modified.update(
        sql_text="SELECT 9::integer AS id",
        sort_contract=None,
        budget={"row_cap": 100},
        export_allowed=True,
        columns=[],
    )
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=modified, headers=headers
    )
    assert saved.status_code == 200, saved.text
    changed = saved.json()
    assert changed["version"] == draft["version"] + 1
    url = "/api/v1/reports/preview_report/rollback"
    body = {"version": changed["version"], "revision_id": revision_id}

    stale = client.post(
        url,
        json={"version": draft["version"], "revision_id": revision_id},
        headers=headers,
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error_class"] == "conflict"
    missing = client.post(
        url,
        json={"version": changed["version"], "revision_id": "9223372036854775807"},
        headers=headers,
    )
    assert missing.status_code == 404, missing.text
    other = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_rollback",
            "title": "Other rollback",
        },
        headers=headers,
    )
    assert other.status_code == 201, other.text
    with psycopg.connect(db_url) as conn:
        foreign_id = _insert_revision(
            conn,
            int(other.json()["report_id"]),
            1,
            owner_id,
            "SELECT 1::integer AS id",
            sha256_hex({"parameters": []}),
        )
    foreign = client.post(
        url,
        json={"version": changed["version"], "revision_id": str(foreign_id)},
        headers=headers,
    )
    assert foreign.status_code == 404, foreign.text
    malformed = client.post(
        url,
        json={"version": changed["version"], "revision_id": "0"},
        headers=headers,
    )
    assert malformed.status_code == 400, malformed.text
    assert client.get("/api/v1/reports/preview_report/draft").json() == changed

    without_csrf = client.post(url, json=body)
    assert without_csrf.status_code == 403, without_csrf.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, owner_id),
        )
    denied_connection = client.post(url, json=body, headers=headers)
    assert denied_connection.status_code == 403, denied_connection.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = true "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, owner_id),
        )
        conn.execute(
            "UPDATE report_acl SET can_edit = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied_edit = client.post(url, json=body, headers=headers)
    assert denied_edit.status_code == 403, denied_edit.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = true "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )

    restored = client.post(url, json=body, headers=headers)
    assert restored.status_code == 200, restored.text
    result = restored.json()
    assert result["version"] == changed["version"] + 1
    assert result["base_revision_id"] == revision_id
    assert result["updated_by"] == str(owner_id)
    assert result["schema_fingerprint"] is None
    assert result["last_preview_at"] is None
    for field in (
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
    ):
        assert result[field] == revision[field], field
    assert client.get("/api/v1/reports/preview_report/draft").json() == result
    with psycopg.connect(db_url) as conn:
        state = conn.execute(
            "SELECT published_revision_id, "
            "(SELECT count(*) FROM publication_event WHERE report_id = %s) "
            "FROM report WHERE id = %s",
            (report_id, report_id),
        ).fetchone()
    assert state == (int(revision_id), 1)

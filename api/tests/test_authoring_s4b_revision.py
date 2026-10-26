"""Read an immutable revision only through its editable parent report."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_authoring_s4b_publish import _insert_revision
from test_preview_s4a import _draft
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


def test_revision_detail_is_scoped_to_report_and_edit_permission(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    sql_text = "SELECT 2::integer AS id"
    with psycopg.connect(db_url) as conn:
        revision_id = _insert_revision(
            conn, report_id, 1, owner_id, sql_text, sha256_hex({"parameters": []})
        )
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )

    url = f"/api/v1/reports/preview_report/revisions/{revision_id}"
    detail = client.get(url)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["revision_id"] == str(revision_id)
    assert body["report_id"] == str(report_id)
    assert body["revision_no"] == 1
    assert body["sql_text"] == sql_text
    assert body["sealed_by"] == str(owner_id)
    assert body["sealed_at"].endswith("Z")
    assert [column["name"] for column in body["columns"]] == ["id"]
    assert body["parameters"] == []
    assert body["links"] == []
    assert "bind_sql" not in body

    other = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_revision",
            "title": "Other revision",
        },
        headers=headers,
    )
    assert other.status_code == 403, other.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = true "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )
    other = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_revision",
            "title": "Other revision",
        },
        headers=headers,
    )
    assert other.status_code == 201, other.text
    wrong_report = client.get(f"/api/v1/reports/other_revision/revisions/{revision_id}")
    assert wrong_report.status_code == 404, wrong_report.text
    assert wrong_report.json()["error_class"] == "not_found"

    missing = client.get("/api/v1/reports/preview_report/revisions/9223372036854775807")
    assert missing.status_code == 404, missing.text
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.get(url)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"

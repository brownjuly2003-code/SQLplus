"""The report ACL principal picker exposes active users through scoped pages."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_preview_s4a import _draft
from test_run_s3b4 import _user
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app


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


def test_acl_principals_are_active_filtered_and_report_scoped(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    owner_id = int(draft["updated_by"])
    alpha_id = _user(db_url, "acl-alpha")
    beta_id = _user(db_url, "acl-beta")
    hidden_id = _user(db_url, "acl-hidden")
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE app_user SET display_name = %s WHERE id = %s",
            ("Special% name", beta_id),
        )
        conn.execute(
            "UPDATE app_user SET is_active = false WHERE id = %s", (hidden_id,)
        )

    url = "/api/v1/reports/preview_report/acl/principals"
    pages = []
    cursor = None
    first_cursor = None
    for index in range(3):
        response = client.get(
            url, params={"limit": 1, **({"cursor": cursor} if cursor else {})}
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert set(page) == {"items", "next_cursor"}
        assert len(page["items"]) == 1
        assert set(page["items"][0]) == {
            "user_id",
            "login",
            "display_name",
            "role",
        }
        pages.extend(page["items"])
        cursor = page["next_cursor"]
        if index == 0:
            first_cursor = cursor
        assert (cursor is None) == (index == 2)
    assert pages == [
        {
            "user_id": str(alpha_id),
            "login": "acl-alpha",
            "display_name": "acl-alpha",
            "role": "viewer",
        },
        {
            "user_id": str(beta_id),
            "login": "acl-beta",
            "display_name": "Special% name",
            "role": "viewer",
        },
        {
            "user_id": str(owner_id),
            "login": "preview-author",
            "display_name": "preview-author",
            "role": "author",
        },
    ]

    found = client.get(url, params={"search": "%"})
    assert found.status_code == 200, found.text
    assert found.json() == {"items": [pages[1]], "next_cursor": None}
    for params in (
        {"cursor": first_cursor, "search": "acl"},
        {"cursor": "invalid"},
        {"limit": 0},
        {"limit": 101},
        {"search": ""},
        {"unexpected": "value"},
    ):
        invalid = client.get(url, params=params)
        assert invalid.status_code == 400, (params, invalid.text)

    other = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_acl_principals",
            "title": "Other ACL report",
        },
        headers=headers,
    )
    assert other.status_code == 201, other.text
    foreign_cursor = client.get(
        "/api/v1/reports/other_acl_principals/acl/principals",
        params={"cursor": first_cursor},
    )
    assert foreign_cursor.status_code == 400, foreign_cursor.text

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_manage_acl = false "
            "WHERE report_id = %s AND user_id = %s",
            (int(draft["report_id"]), owner_id),
        )
    denied = client.get(url)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"
    missing = client.get("/api/v1/reports/no_such_report/acl/principals")
    assert missing.status_code == 404, missing.text

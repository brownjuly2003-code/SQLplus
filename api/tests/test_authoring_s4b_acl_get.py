"""Report ACL reads require the report's manage permission."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_preview_s4a import _draft
from test_run_s3b4 import _login, _user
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


def test_report_acl_read_is_scoped_and_does_not_require_connection_use(
    db_url: str, client: TestClient
) -> None:
    draft, _ = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    viewer_id = _user(db_url, "acl-viewer")
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO report_acl (report_id, role, can_view) "
            "VALUES (%s, 'viewer', true)",
            (report_id,),
        )
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view_pii) "
            "VALUES (%s, %s, true)",
            (report_id, viewer_id),
        )
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )

    url = "/api/v1/reports/preview_report/acl"
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "report_id": str(report_id),
        "entries": [
            {
                "role": "viewer",
                "user_id": None,
                "can_view": True,
                "can_view_pii": False,
                "can_export": False,
                "can_edit": False,
                "can_publish": False,
                "can_manage_acl": False,
            },
            {
                "role": None,
                "user_id": str(owner_id),
                "can_view": True,
                "can_view_pii": True,
                "can_export": True,
                "can_edit": True,
                "can_publish": True,
                "can_manage_acl": True,
            },
            {
                "role": None,
                "user_id": str(viewer_id),
                "can_view": False,
                "can_view_pii": True,
                "can_export": False,
                "can_edit": False,
                "can_publish": False,
                "can_manage_acl": False,
            },
        ],
    }

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_manage_acl = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.get(url)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"

    _user(db_url, "acl-admin", "admin")
    _login(client, "acl-admin")
    denied_admin = client.get(url)
    assert denied_admin.status_code == 403, denied_admin.text
    assert denied_admin.json()["error_class"] == "denied"
    missing = client.get("/api/v1/reports/no_such_report/acl")
    assert missing.status_code == 404, missing.text


def test_report_acl_full_replacement_preserves_an_effective_manager(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    _user(db_url, "acl-manager", "author")
    url = "/api/v1/reports/preview_report/acl"
    original = client.get(url).json()
    owner = original["entries"][0]
    assert owner["user_id"] == str(owner_id)
    role_author = {
        "role": "author",
        "user_id": None,
        "can_view": True,
        "can_view_pii": False,
        "can_export": False,
        "can_edit": True,
        "can_publish": False,
        "can_manage_acl": True,
    }
    role_viewer = dict(role_author, role="viewer", can_manage_acl=True)

    for replacement in ([], [role_viewer]):
        rejected = client.put(url, json={"entries": replacement}, headers=headers)
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error_class"] == "conflict"
        assert client.get(url).json() == original

    for replacement in ([owner, owner], [dict(owner, user_id="999999999")]):
        invalid = client.put(url, json={"entries": replacement}, headers=headers)
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["error_class"] == "invalid_request"
        assert client.get(url).json() == original

    without_csrf = client.put(url, json={"entries": [owner]})
    assert without_csrf.status_code == 403, without_csrf.text
    assert without_csrf.json()["error_class"] == "csrf"

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )
    added = client.put(url, json={"entries": [owner, role_author]}, headers=headers)
    assert added.status_code == 200, added.text
    expected = {"report_id": str(report_id), "entries": [role_author, owner]}
    assert added.json() == expected
    assert client.get(url).json() == expected

    removed_owner = client.put(url, json={"entries": [role_author]}, headers=headers)
    assert removed_owner.status_code == 200, removed_owner.text
    assert removed_owner.json() == {
        "report_id": str(report_id),
        "entries": [role_author],
    }
    _login(client, "acl-manager")
    assert client.get(url).json() == removed_owner.json()

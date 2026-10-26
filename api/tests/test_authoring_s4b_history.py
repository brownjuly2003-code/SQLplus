"""Revision history is scoped to one editable report and paginated."""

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


def test_history_paginates_revisions_and_their_publication_events(
    db_url: str, client: TestClient
) -> None:
    draft, _ = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    with psycopg.connect(db_url) as conn:
        revisions = [
            _insert_revision(
                conn,
                report_id,
                number,
                owner_id,
                f"SELECT {number}::integer AS id",
                sha256_hex({"parameters": []}),
            )
            for number in (1, 2, 3)
        ]
        for action, revision_id, note, key in (
            ("publish", revisions[0], "First", "history-publish-1"),
            ("retire", revisions[0], "Retired", "history-retire-1"),
            ("publish", revisions[1], "Second", "history-publish-2"),
        ):
            conn.execute(
                "INSERT INTO publication_event (report_id, revision_id, action, "
                "actor_id, idempotency_key, note) VALUES (%s, %s, %s, %s, %s, %s)",
                (report_id, revision_id, action, owner_id, key, note),
            )
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )

    url = "/api/v1/reports/preview_report/history"
    pages = []
    cursor = None
    for _ in range(3):
        response = client.get(
            url, params={"limit": 1, **({"cursor": cursor} if cursor else {})}
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert set(page) == {"items", "next_cursor"}
        assert len(page["items"]) == 1
        pages.append(page["items"][0])
        cursor = page["next_cursor"]
    assert cursor is None
    assert [item["revision"]["revision_no"] for item in pages] == [3, 2, 1]
    assert [item["revision"]["revision_id"] for item in pages] == [
        str(revisions[2]),
        str(revisions[1]),
        str(revisions[0]),
    ]
    assert set(pages[0]["revision"]) == {
        "revision_id",
        "revision_no",
        "sql_hash",
        "param_contract_hash",
        "schema_fingerprint",
        "sealed_by",
        "sealed_at",
        "note",
    }
    assert pages[0]["revision"]["sealed_by"] == str(owner_id)
    assert pages[0]["revision"]["sealed_at"].endswith("Z")
    assert pages[0]["publication_events"] == []
    assert [event["action"] for event in pages[1]["publication_events"]] == ["publish"]
    assert [event["action"] for event in pages[2]["publication_events"]] == [
        "publish",
        "retire",
    ]
    assert [event["note"] for event in pages[2]["publication_events"]] == [
        "First",
        "Retired",
    ]
    assert all(
        set(event) == {"event_id", "action", "actor_id", "at", "note"}
        and event["actor_id"] == str(owner_id)
        and event["at"].endswith("Z")
        for item in pages
        for event in item["publication_events"]
    )


def test_history_rejects_bad_cursor_and_missing_edit_right(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    with psycopg.connect(db_url) as conn:
        for number in (1, 2):
            _insert_revision(
                conn,
                report_id,
                number,
                owner_id,
                f"SELECT {number}::integer AS id",
                sha256_hex({"parameters": []}),
            )
    url = "/api/v1/reports/preview_report/history"
    first = client.get(url, params={"limit": 1})
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert cursor
    for params in (
        {"cursor": cursor + "x"},
        {"cursor": ""},
        {"limit": 0},
        {"limit": 101},
        {"limit": 1, "extra": "x"},
    ):
        bad = client.get(url, params=params)
        assert bad.status_code == 400, bad.text
        assert bad.json()["error_class"] == "invalid_request"

    second = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_history",
            "title": "Other history",
        },
        headers=headers,
    )
    assert second.status_code == 201, second.text
    foreign = client.get(
        "/api/v1/reports/other_history/history", params={"cursor": cursor}
    )
    assert foreign.status_code == 400, foreign.text
    assert foreign.json()["error_class"] == "invalid_request"

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.get(url)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"

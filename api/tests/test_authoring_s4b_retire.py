"""Retire the current publication with independent ACL and replay semantics."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4b_publish import _insert_revision
from test_authoring_s4b_seal import _ready_draft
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


def test_retire_requires_publish_and_connection_acl_then_replays(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    connection_id = int(draft["connection_id"])
    seal = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"]},
        headers=dict(headers, **{"Idempotency-Key": "seal-retire-r1"}),
    )
    assert seal.status_code == 201, seal.text
    revision_id = seal.json()["revision_id"]
    publish = client.post(
        "/api/v1/reports/preview_report/publish",
        json={"revision_id": revision_id},
        headers=dict(headers, **{"Idempotency-Key": "publication-r1"}),
    )
    assert publish.status_code == 200, publish.text

    url = "/api/v1/reports/preview_report/retire"
    body = {"revision_id": revision_id, "note": "Archived"}
    retire_headers = dict(headers, **{"Idempotency-Key": "publication-r1"})
    assert client.post(url, json=body, headers=headers).status_code == 400
    assert (
        client.post(url, json={"revision_id": "0"}, headers=retire_headers).status_code
        == 400
    )

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_publish = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.post(url, json=body, headers=retire_headers)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_publish = true, can_edit = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, owner_id),
        )
    no_connection = client.post(url, json=body, headers=retire_headers)
    assert no_connection.status_code == 403, no_connection.text
    assert no_connection.json()["error_class"] == "denied"

    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM publication_event").fetchone() == (1,)
        conn.execute(
            "UPDATE connection_acl SET can_use = true "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, owner_id),
        )
    stale = client.post(
        url,
        json={"revision_id": str(int(revision_id) + 1)},
        headers=dict(headers, **{"Idempotency-Key": "retire-stale"}),
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error_class"] == "conflict"
    retired = client.post(url, json=body, headers=retire_headers)
    assert retired.status_code == 200, retired.text
    result = retired.json()
    assert result["report_id"] == str(report_id)
    assert result["revision_id"] == revision_id
    assert result["published_revision_id"] is None
    assert result["action"] == "retire"
    assert result["actor_id"] == str(owner_id)
    assert result["event_id"].isdigit()
    assert result["at"].endswith("Z")
    assert client.post(url, json=body, headers=retire_headers).json() == result

    changed_note = client.post(
        url, json=dict(body, note="Changed"), headers=retire_headers
    )
    assert changed_note.status_code == 409, changed_note.text
    assert changed_note.json()["error_class"] == "idempotency_conflict"
    wrong_revision = client.post(
        url,
        json={"revision_id": str(int(revision_id) + 1), "note": "Archived"},
        headers=retire_headers,
    )
    assert wrong_revision.status_code == 409, wrong_revision.text
    assert wrong_revision.json()["error_class"] == "idempotency_conflict"
    already_empty = client.post(
        url,
        json=body,
        headers=dict(headers, **{"Idempotency-Key": "retire-again"}),
    )
    assert already_empty.status_code == 409, already_empty.text
    assert already_empty.json()["error_class"] == "conflict"

    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT published_revision_id FROM report WHERE id = %s", (report_id,)
        ).fetchone() == (None,)
        events = conn.execute(
            "SELECT action, revision_id, note FROM publication_event "
            "WHERE report_id = %s ORDER BY id",
            (report_id,),
        ).fetchall()
    assert events == [
        ("publish", int(revision_id), None),
        ("retire", int(revision_id), "Archived"),
    ]


def test_retire_target_with_published_incoming_link(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    target_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    target_hash = sha256_hex(
        {"parameters": [{"name": "id", "pg_type": "integer", "required": True}]}
    )
    with psycopg.connect(db_url) as conn:
        target_revision = _insert_revision(
            conn, target_id, 1, owner_id, "SELECT :id::integer AS id", target_hash
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (target_revision, target_id),
        )
        source = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "SELECT connection_id, 'linked_source', 'Source', owner_id "
            "FROM report WHERE id = %s RETURNING id",
            (target_id,),
        ).fetchone()
        assert source is not None
        source_id = int(source[0])
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_publish) "
            "VALUES (%s, %s, true)",
            (source_id, owner_id),
        )
        source_revision = _insert_revision(
            conn,
            source_id,
            1,
            owner_id,
            "SELECT 1::integer AS id",
            sha256_hex({"parameters": []}),
            trigger=True,
        )
        conn.execute(
            "INSERT INTO revision_link (revision_id, trigger_column, "
            "target_report_id, target_param_contract_hash, mapping, label) "
            "VALUES (%s, 'id', %s, %s, %s, 'Open target')",
            (source_revision, target_id, target_hash, Jsonb({"id": "id"})),
        )
    published_source = client.post(
        "/api/v1/reports/linked_source/publish",
        json={"revision_id": str(source_revision)},
        headers=dict(headers, **{"Idempotency-Key": "publish-linked-source"}),
    )
    assert published_source.status_code == 200, published_source.text

    retired = client.post(
        "/api/v1/reports/preview_report/retire",
        json={"revision_id": str(target_revision)},
        headers=dict(headers, **{"Idempotency-Key": "retire-linked-target"}),
    )
    assert retired.status_code == 200, retired.text
    assert retired.json()["published_revision_id"] is None
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT published_revision_id FROM report WHERE id IN (%s, %s) ORDER BY id",
            (target_id, source_id),
        ).fetchall() == [(None,), (source_revision,)]

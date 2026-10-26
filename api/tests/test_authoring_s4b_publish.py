"""Publish sealed revisions with independent ACL and replay semantics."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4a_create import _put_body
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


def _insert_revision(
    conn: psycopg.Connection,
    report_id: int,
    revision_no: int,
    owner_id: int,
    sql: str,
    param_hash: str,
    *,
    trigger: bool = False,
) -> int:
    row = conn.execute(
        "INSERT INTO report_revision (report_id, revision_no, "
        "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
        "bind_sql, visualization, sort_contract, budget, export_budget, "
        "export_allowed, param_contract_hash, schema_fingerprint, sealed_by) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s, 'table', %s, %s, %s, "
        "false, %s, %s, %s) RETURNING id",
        (
            report_id,
            revision_no,
            f"seal-{report_id}-{revision_no}",
            sql,
            hashlib.sha256(sql.encode("utf-8")).hexdigest(),
            sql,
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
            param_hash,
            sha256_hex({"columns": [{"name": "id", "pg_type": "integer"}]}),
            owner_id,
        ),
    ).fetchone()
    assert row is not None
    revision_id = int(row[0])
    conn.execute(
        "INSERT INTO revision_column (revision_id, name, pg_type, label, "
        "visible, sortable, is_key, is_link_trigger, sensitivity, position) "
        "VALUES (%s, 'id', 'integer', 'ID', true, true, true, %s, 'none', 0)",
        (revision_id, trigger),
    )
    return revision_id


def test_publish_requires_publish_and_connection_acl_then_records_replacement(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    connection_id = int(draft["connection_id"])
    seal = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"]},
        headers=dict(headers, **{"Idempotency-Key": "seal-publish-r1"}),
    )
    assert seal.status_code == 201, seal.text
    first_revision = seal.json()["revision_id"]
    url = "/api/v1/reports/preview_report/publish"
    first_body = {"revision_id": first_revision, "note": "First"}
    first_headers = dict(headers, **{"Idempotency-Key": "publish-r1"})
    assert client.post(url, json=first_body, headers=headers).status_code == 400
    assert (
        client.post(url, json={"revision_id": "0"}, headers=first_headers).status_code
        == 400
    )

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_publish = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.post(url, json=first_body, headers=first_headers)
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
    no_connection = client.post(url, json=first_body, headers=first_headers)
    assert no_connection.status_code == 403, no_connection.text
    assert no_connection.json()["error_class"] == "denied"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM publication_event").fetchone() == (0,)
        conn.execute(
            "UPDATE connection_acl SET can_use = true "
            "WHERE connection_id = %s AND user_id = %s",
            (connection_id, owner_id),
        )

    published = client.post(url, json=first_body, headers=first_headers)
    assert published.status_code == 200, published.text
    first = published.json()
    assert first["report_id"] == str(report_id)
    assert first["revision_id"] == first_revision
    assert first["published_revision_id"] == first_revision
    assert first["action"] == "publish"
    assert first["actor_id"] == str(owner_id)
    assert first["event_id"].isdigit()
    assert first["at"].endswith("Z")
    assert client.post(url, json=first_body, headers=first_headers).json() == first
    changed_note = client.post(
        url,
        json=dict(first_body, note="Changed"),
        headers=first_headers,
    )
    assert changed_note.status_code == 409, changed_note.text
    assert changed_note.json()["error_class"] == "idempotency_conflict"

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = true "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    changed = _put_body(draft)
    changed["columns"] = [dict(item, label="Revised") for item in draft["columns"]]
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=changed, headers=headers
    )
    assert saved.status_code == 200, saved.text
    second_seal = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": saved.json()["version"]},
        headers=dict(headers, **{"Idempotency-Key": "seal-publish-r2"}),
    )
    assert second_seal.status_code == 201, second_seal.text
    second_revision = second_seal.json()["revision_id"]
    second = client.post(
        url,
        json={"revision_id": second_revision, "note": "Second"},
        headers=dict(headers, **{"Idempotency-Key": "publish-r2"}),
    )
    assert second.status_code == 200, second.text
    assert second.json()["published_revision_id"] == second_revision
    assert second.json()["event_id"] != first["event_id"]
    assert client.post(url, json=first_body, headers=first_headers).json() == first
    wrong_revision = client.post(
        url,
        json={"revision_id": second_revision, "note": "First"},
        headers=first_headers,
    )
    assert wrong_revision.status_code == 409, wrong_revision.text
    assert wrong_revision.json()["error_class"] == "idempotency_conflict"
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT published_revision_id FROM report WHERE id = %s", (report_id,)
        ).fetchone() == (int(second_revision),)
        events = conn.execute(
            "SELECT action, revision_id, note FROM publication_event "
            "WHERE report_id = %s ORDER BY id",
            (report_id,),
        ).fetchall()
    assert events == [
        ("publish", int(first_revision), "First"),
        ("retire", int(first_revision), "replaced by publish"),
        ("publish", int(second_revision), "Second"),
    ]


def test_publish_blocks_stale_outgoing_and_incoming_links(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    target_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    target_hash = sha256_hex(
        {"parameters": [{"name": "id", "pg_type": "integer", "required": True}]}
    )
    other_hash = sha256_hex(
        {"parameters": [{"name": "other", "pg_type": "integer", "required": True}]}
    )
    with psycopg.connect(db_url) as conn:
        target_r1 = _insert_revision(
            conn, target_id, 1, owner_id, "SELECT :id::integer AS id", target_hash
        )
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, position) VALUES (%s, 'id', 'integer', 'number', true, 0)",
            (target_r1,),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (target_r1, target_id),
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
            "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
            (source_id, owner_id),
        )
        # The publisher sees the source: a conflict names only such reports.
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view, can_publish) "
            "VALUES (%s, %s, true, true)",
            (source_id, owner_id),
        )
        source_r1 = _insert_revision(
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
            (source_r1, target_id, target_hash, Jsonb({"id": "id"})),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s",
            (target_id,),
        )
    source_url = "/api/v1/reports/linked_source/publish"
    source_body = {"revision_id": str(source_r1)}
    source_headers = dict(headers, **{"Idempotency-Key": "publish-source"})
    outgoing = client.post(source_url, json=source_body, headers=source_headers)
    assert outgoing.status_code == 409, outgoing.text
    assert outgoing.json()["error_class"] == "conflict"
    assert outgoing.json()["details"]["links"] == [
        {"report_slug": "preview_report", "trigger_column": "id"}
    ]

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (target_r1, target_id),
        )
    valid_source = client.post(source_url, json=source_body, headers=source_headers)
    assert valid_source.status_code == 200, valid_source.text

    with psycopg.connect(db_url) as conn:
        target_r2 = _insert_revision(
            conn, target_id, 2, owner_id, "SELECT :other::integer AS id", other_hash
        )
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, position) VALUES (%s, 'other', 'integer', 'number', true, 0)",
            (target_r2,),
        )
    foreign = client.post(
        "/api/v1/reports/preview_report/publish",
        json={"revision_id": str(source_r1)},
        headers=dict(headers, **{"Idempotency-Key": "publish-foreign"}),
    )
    assert foreign.status_code == 409, foreign.text
    assert foreign.json()["error_class"] == "conflict"
    incoming = client.post(
        "/api/v1/reports/preview_report/publish",
        json={"revision_id": str(target_r2)},
        headers=dict(headers, **{"Idempotency-Key": "publish-target-r2"}),
    )
    assert incoming.status_code == 409, incoming.text
    assert incoming.json()["error_class"] == "conflict"
    assert incoming.json()["details"]["links"] == [
        {"report_slug": "linked_source", "trigger_column": "id"}
    ]
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT published_revision_id FROM report WHERE id = %s", (target_id,)
        ).fetchone() == (target_r1,)
        assert conn.execute(
            "SELECT count(*) FROM publication_event WHERE report_id = %s", (target_id,)
        ).fetchone() == (0,)

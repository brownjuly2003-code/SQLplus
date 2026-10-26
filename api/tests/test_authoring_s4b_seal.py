"""Seal a previewed draft into an immutable report revision."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4a_create import _put_body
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


def _ready_draft(db_url: str, client: TestClient) -> tuple[dict, dict]:
    draft, headers = _draft(
        db_url, client, "SELECT 1::integer AS id, 'ok'::text AS note"
    )
    preview = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    body = _put_body(captured)
    body["columns"] = [
        dict(column, sortable=True, is_key=True) if column["name"] == "id" else column
        for column in captured["columns"]
    ]
    body["sort_contract"] = [
        {"column": "id", "direction": "asc", "nulls": "last", "tie_breaker": True}
    ]
    response = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json(), headers


def test_seal_copies_revision_and_replays_after_draft_changes(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    url = "/api/v1/reports/preview_report/seal"
    seal_headers = dict(headers, **{"Idempotency-Key": "seal-1"})
    sealed = client.post(
        url, json={"version": draft["version"], "note": "First"}, headers=seal_headers
    )
    assert sealed.status_code == 201, sealed.text
    revision = sealed.json()
    assert revision["revision_no"] == 1
    assert revision["source_draft_version"] == draft["version"]
    assert revision["sql_text"] == draft["sql_text"]
    assert (
        revision["sql_hash"]
        == hashlib.sha256(draft["sql_text"].encode("utf-8")).hexdigest()
    )
    assert revision["param_contract_hash"] == sha256_hex({"parameters": []})
    assert revision["schema_fingerprint"] == draft["schema_fingerprint"]
    assert revision["sort_contract"] == draft["sort_contract"]
    assert revision["note"] == "First"
    assert "bind_sql" not in revision
    assert [column["name"] for column in revision["columns"]] == ["id", "note"]
    assert revision["parameters"] == []
    assert revision["links"] == []
    with psycopg.connect(db_url) as conn:
        counts = conn.execute(
            "SELECT (SELECT count(*) FROM report_revision WHERE report_id = %s), "
            "(SELECT count(*) FROM revision_column WHERE revision_id = %s)",
            (int(draft["report_id"]), int(revision["revision_id"])),
        ).fetchone()
    assert counts == (1, 2)

    changed = _put_body(draft)
    changed["sql_text"] = "SELECT 2::integer AS id"
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=changed, headers=headers
    )
    assert saved.status_code == 200, saved.text
    replay = client.post(
        url, json={"version": draft["version"], "note": "First"}, headers=seal_headers
    )
    assert replay.status_code == 201, replay.text
    assert replay.json() == revision
    changed_note = client.post(
        url, json={"version": draft["version"], "note": "Changed"}, headers=seal_headers
    )
    assert changed_note.status_code == 409, changed_note.text
    assert changed_note.json()["error_class"] == "idempotency_conflict"
    wrong_version = client.post(
        url,
        json={"version": saved.json()["version"]},
        headers=seal_headers,
    )
    assert wrong_version.status_code == 409, wrong_version.text
    assert wrong_version.json()["error_class"] == "idempotency_conflict"
    stale = client.post(
        url,
        json={"version": draft["version"]},
        headers=dict(headers, **{"Idempotency-Key": "seal-2"}),
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error_class"] == "conflict"


def test_seal_requires_preview_total_sort_and_idempotency_key(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    url = "/api/v1/reports/preview_report/seal"
    missing_key = client.post(url, json={"version": draft["version"]}, headers=headers)
    assert missing_key.status_code == 400, missing_key.text
    seal_headers = dict(headers, **{"Idempotency-Key": "seal-unready"})
    unpreviewed = client.post(
        url, json={"version": draft["version"]}, headers=seal_headers
    )
    assert unpreviewed.status_code == 422, unpreviewed.text
    assert unpreviewed.json()["error_class"] == "sql_rejected"
    preview = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    captured = client.get("/api/v1/reports/preview_report/draft").json()
    unsorted = client.post(
        url, json={"version": captured["version"]}, headers=seal_headers
    )
    assert unsorted.status_code == 422, unsorted.text
    assert unsorted.json()["error_class"] == "sql_rejected"
    with psycopg.connect(db_url) as conn:
        count = conn.execute("SELECT count(*) FROM report_revision").fetchone()
    assert count == (0,)


def test_seal_rejects_injected_dangling_and_sensitive_link_sources(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    report_id = int(draft["report_id"])
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE draft_column SET is_link_trigger = true "
            "WHERE draft_id = %s AND name = 'id'",
            (report_id,),
        )
        target = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "SELECT connection_id, 'seal_target', 'Target', owner_id "
            "FROM report WHERE id = %s RETURNING id",
            (report_id,),
        ).fetchone()
        assert target is not None
        link = conn.execute(
            "INSERT INTO draft_link (draft_id, trigger_column, target_report_id, "
            "target_param_contract_hash, mapping, label) "
            "VALUES (%s, 'id', %s, %s, %s, 'Open target') RETURNING id",
            (report_id, target[0], "0" * 64, Jsonb({"id": "missing"})),
        ).fetchone()
        assert link is not None
    url = "/api/v1/reports/preview_report/seal"
    seal_headers = dict(headers, **{"Idempotency-Key": "seal-bad-source"})
    dangling = client.post(
        url, json={"version": draft["version"]}, headers=seal_headers
    )
    assert dangling.status_code == 400, dangling.text
    assert dangling.json()["error_class"] == "invalid_request"

    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE draft_link SET mapping = %s WHERE id = %s",
            (Jsonb({"id": "note"}), link[0]),
        )
        conn.execute(
            "UPDATE draft_column SET sensitivity = 'pii' "
            "WHERE draft_id = %s AND name = 'note'",
            (report_id,),
        )
    sensitive = client.post(
        url, json={"version": draft["version"]}, headers=seal_headers
    )
    assert sensitive.status_code == 400, sensitive.text
    assert sensitive.json()["error_class"] == "invalid_request"
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT count(*) FROM report_revision WHERE report_id = %s",
            (report_id,),
        ).fetchone() == (0,)


def test_seal_mapping_names_must_exist_on_published_target(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    report_id = int(draft["report_id"])
    sql = "SELECT :id AS id"
    target_hash = sha256_hex(
        {"parameters": [{"name": "id", "pg_type": "integer", "required": True}]}
    )
    with psycopg.connect(db_url) as conn:
        source = conn.execute(
            "SELECT connection_id, owner_id FROM report WHERE id = %s", (report_id,)
        ).fetchone()
        assert source is not None
        target = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "VALUES (%s, 'seal_target', 'Target', %s) RETURNING id",
            (source[0], source[1]),
        ).fetchone()
        assert target is not None
        # A link names only a target its author sees.
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view) "
            "VALUES (%s, %s, true)",
            (target[0], source[1]),
        )
        revision = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, "
            "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
            "bind_sql, visualization, sort_contract, budget, export_budget, "
            "export_allowed, param_contract_hash, schema_fingerprint, sealed_by) "
            "VALUES (%s, 1, 'target-seal', 1, %s, %s, %s, 'table', %s, %s, %s, "
            "false, %s, %s, %s) RETURNING id",
            (
                target[0],
                sql,
                hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                "SELECT %(id)s AS id",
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
                target_hash,
                sha256_hex({"columns": [{"name": "id", "pg_type": "integer"}]}),
                source[1],
            ),
        ).fetchone()
        assert revision is not None
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, position) VALUES (%s, 'id', 'integer', 'number', true, 0)",
            (revision[0],),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (revision[0], target[0]),
        )
        conn.execute(
            "UPDATE draft_column SET is_link_trigger = true "
            "WHERE draft_id = %s AND name = 'id'",
            (report_id,),
        )
        link = conn.execute(
            "INSERT INTO draft_link (draft_id, trigger_column, target_report_id, "
            "target_param_contract_hash, mapping, label) "
            "VALUES (%s, 'id', %s, %s, %s, 'Open target') RETURNING id",
            (report_id, target[0], target_hash, Jsonb({"unknown": "id"})),
        ).fetchone()
        assert link is not None

    url = "/api/v1/reports/preview_report/seal"
    seal_headers = dict(headers, **{"Idempotency-Key": "seal-target-mapping"})
    invalid = client.post(url, json={"version": draft["version"]}, headers=seal_headers)
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["error_class"] == "invalid_request"
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT count(*) FROM report_revision WHERE report_id = %s",
            (report_id,),
        ).fetchone() == (0,)
        conn.execute(
            "UPDATE draft_link SET mapping = %s WHERE id = %s",
            (Jsonb({"id": "id"}), link[0]),
        )
    valid = client.post(url, json={"version": draft["version"]}, headers=seal_headers)
    assert valid.status_code == 201, valid.text
    assert valid.json()["links"][0]["mapping"] == {"id": "id"}

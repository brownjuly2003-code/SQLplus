"""Compare immutable revisions through the editable report boundary."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4b_publish import _insert_revision
from test_preview_s4a import _draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.jcs import sha256_hex
from sqlplus.report_diff import revision_diff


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


def test_sql_diff_includes_final_line_ending_change() -> None:
    before = {
        "revision_id": "1",
        "sql_text": "SELECT 1",
        "visualization": "table",
        "chart_config": None,
        "sort_contract": [],
        "budget": {},
        "export_budget": {},
        "export_allowed": False,
        "parameters": [],
        "columns": [],
        "links": [],
    }
    after = before | {"revision_id": "2", "sql_text": "SELECT 1\n"}
    diff = revision_diff(before, after)
    assert diff["sql_unified_diff"]


def test_revision_diff_uses_previous_number_and_scopes_both_revisions(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    report_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    old_sql = "SELECT 1::integer AS id"
    new_sql = "SELECT 2::integer AS id"
    with psycopg.connect(db_url) as conn:
        old_id = _insert_revision(
            conn,
            report_id,
            1,
            owner_id,
            old_sql,
            sha256_hex({"parameters": []}),
            trigger=True,
        )
        row = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, "
            "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
            "bind_sql, visualization, chart_config, sort_contract, budget, "
            "export_budget, export_allowed, param_contract_hash, "
            "schema_fingerprint, sealed_by) "
            "SELECT report_id, 2, 'seal-diff-2', source_draft_version, %s, %s, "
            "%s, visualization, chart_config, sort_contract, %s, export_budget, "
            "export_allowed, param_contract_hash, schema_fingerprint, sealed_by "
            "FROM report_revision WHERE id = %s RETURNING id",
            (
                new_sql,
                hashlib.sha256(new_sql.encode()).hexdigest(),
                new_sql,
                Jsonb({"row_cap": 100}),
                old_id,
            ),
        ).fetchone()
        assert row is not None
        new_id = int(row[0])
        conn.execute(
            "INSERT INTO revision_column (revision_id, name, pg_type, label, "
            "visible, sortable, is_key, is_link_trigger, sensitivity, position) "
            "VALUES (%s, 'id', 'integer', 'Identifier', true, true, true, "
            "true, 'none', 0)",
            (new_id,),
        )
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, sensitivity, position) "
            "VALUES (%s, 'p', 'integer', 'number', false, 'none', 0)",
            (new_id,),
        )
        conn.execute(
            "INSERT INTO revision_link (revision_id, trigger_column, "
            "target_report_id, target_param_contract_hash, mapping, label) "
            "VALUES (%s, 'id', %s, %s, %s, 'Details')",
            (new_id, report_id, sha256_hex({"parameters": []}), Jsonb({"p": "id"})),
        )

    url = f"/api/v1/reports/preview_report/revisions/{new_id}/diff"
    response = client.get(url)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "from_revision_id",
        "to_revision_id",
        "sql_unified_diff",
        "changes",
    }
    assert (body["from_revision_id"], body["to_revision_id"]) == (
        str(old_id),
        str(new_id),
    )
    assert "-" + old_sql in body["sql_unified_diff"]
    assert "+" + new_sql in body["sql_unified_diff"]
    changes = body["changes"]
    assert set(changes) == {"parameters", "columns", "links", "settings"}
    assert {item["path"]: item["op"] for item in changes["parameters"]} == {
        "/parameters/0": "add"
    }
    assert any(
        item["path"] == "/columns/0/label"
        and item["before"] == "ID"
        and item["after"] == "Identifier"
        for item in changes["columns"]
    )
    assert {item["path"]: item["op"] for item in changes["links"]} == {
        "/links/0": "add"
    }
    assert any(
        item["path"] == "/settings/budget/row_cap"
        and item["op"] == "add"
        and item["after"] == 100
        for item in changes["settings"]
    )

    explicit = client.get(url, params={"against_revision_id": str(new_id)})
    assert explicit.status_code == 200, explicit.text
    assert explicit.json()["sql_unified_diff"] == ""
    assert all(not value for value in explicit.json()["changes"].values())
    assert (
        client.get(
            f"/api/v1/reports/preview_report/revisions/{old_id}/diff"
        ).status_code
        == 404
    )
    for query in (
        "against_revision_id=0",
        "against_revision_id=abc",
        "x=1",
        "against_revision_id=1&against_revision_id=2",
    ):
        invalid = client.get(url + "?" + query)
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["error_class"] == "invalid_request"

    other = client.post(
        "/api/v1/reports",
        json={
            "connection_id": draft["connection_id"],
            "slug": "other_diff",
            "title": "Other diff",
        },
        headers=headers,
    )
    assert other.status_code == 201, other.text
    foreign_path = f"/api/v1/reports/other_diff/revisions/{new_id}/diff"
    assert client.get(foreign_path).status_code == 404
    with psycopg.connect(db_url) as conn:
        foreign_id = _insert_revision(
            conn,
            int(other.json()["report_id"]),
            1,
            owner_id,
            old_sql,
            sha256_hex({"parameters": []}),
        )
    foreign_against = client.get(url, params={"against_revision_id": str(foreign_id)})
    assert foreign_against.status_code == 404
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE connection_acl SET can_use = false "
            "WHERE connection_id = %s AND user_id = %s",
            (int(draft["connection_id"]), owner_id),
        )
    assert client.get(url).status_code == 200
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_acl SET can_edit = false "
            "WHERE report_id = %s AND user_id = %s",
            (report_id, owner_id),
        )
    denied = client.get(url)
    assert denied.status_code == 403, denied.text
    assert denied.json()["error_class"] == "denied"

"""Admin CLI Git-format revision export and import."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4b_seal import _ready_draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.cli import main as cli_main
from sqlplus.jcs import canonicalize, sha256_hex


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


def test_revision_export_is_canonical_atomic_and_recorded(
    db_url: str, client: TestClient, tmp_path: Path
) -> None:
    draft, headers = _ready_draft(db_url, client)
    sealed = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"], "note": "Git copy"},
        headers=dict(headers, **{"Idempotency-Key": "git-export-seal"}),
    )
    assert sealed.status_code == 201, sealed.text
    revision = sealed.json()
    output = tmp_path / "revision.json"
    command = [
        "revisions",
        "export",
        "--slug",
        "preview_report",
        "--revision-id",
        revision["revision_id"],
        "--output",
        str(output),
    ]
    assert cli_main(command) == 0
    written = output.read_bytes()
    payload = json.loads(written)
    assert written == canonicalize(payload).encode("utf-8")
    assert set(payload) == {"format_version", "report", "revision"}
    assert payload["format_version"] == 1
    assert payload["report"] == {
        "slug": "preview_report",
        "title": "Preview report",
        "description": "",
        "folder": "",
    }
    saved_revision = payload["revision"]
    assert saved_revision["sql_text"] == revision["sql_text"]
    assert saved_revision["sql_hash"] == revision["sql_hash"]
    assert saved_revision["param_contract_hash"] == revision["param_contract_hash"]
    assert saved_revision["schema_fingerprint"] == revision["schema_fingerprint"]
    assert saved_revision["columns"] == revision["columns"]
    assert saved_revision["parameters"] == revision["parameters"]
    assert saved_revision["links"] == []
    assert "bind_sql" not in written.decode("utf-8")
    assert "seal_idempotency_key" not in saved_revision
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT revision_id, path FROM git_export WHERE revision_id = %s",
            (int(revision["revision_id"]),),
        ).fetchall()
    assert rows == [(int(revision["revision_id"]), str(output.resolve()))]

    assert cli_main(command) == 0
    assert output.read_bytes() == written
    with psycopg.connect(db_url) as conn:
        count = conn.execute("SELECT count(*) FROM git_export").fetchone()
    assert count == (1,)

    missing = command.copy()
    missing[missing.index("--revision-id") + 1] = "9223372036854775807"
    assert cli_main(missing) != 0
    assert output.read_bytes() == written


def test_revision_import_round_trip_and_atomic_rejection(
    db_url: str, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft, headers = _ready_draft(db_url, client)
    sealed = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"], "note": "Git copy"},
        headers=dict(headers, **{"Idempotency-Key": "git-import-seal"}),
    )
    assert sealed.status_code == 201, sealed.text
    revision = sealed.json()
    source = tmp_path / "revision.json"
    assert (
        cli_main(
            [
                "revisions",
                "export",
                "--slug",
                "preview_report",
                "--revision-id",
                revision["revision_id"],
                "--output",
                str(source),
            ]
        )
        == 0
    )
    payload = json.loads(source.read_bytes())

    with throwaway_database(require_postgres()) as target_url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", target_url)
        upgrade_head()
        with psycopg.connect(target_url) as conn:
            owner = conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "VALUES ('git-owner', 'Git owner', 'author', '$argon2id$test') "
                "RETURNING id"
            ).fetchone()
            connection = conn.execute(
                "INSERT INTO connection (name, host, dbname, username, "
                "secret_provider, secret_payload) "
                "VALUES ('git-target', 'localhost', 'northwind', 'northwind_ro', "
                "'env', %s) RETURNING id",
                (Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW"}),),
            ).fetchone()
        assert owner is not None and connection is not None
        command = [
            "revisions",
            "import",
            "--input",
            str(source),
            "--connection-id",
            str(connection[0]),
            "--owner-id",
            str(owner[0]),
        ]
        assert cli_main(command) == 0
        with psycopg.connect(target_url) as conn:
            imported = conn.execute(
                "SELECT r.slug, r.connection_id, r.owner_id, "
                "r.published_revision_id, v.revision_no, v.sql_hash, "
                "v.param_contract_hash, v.schema_fingerprint, v.bind_sql "
                "FROM report r JOIN report_revision v ON v.report_id = r.id"
            ).fetchone()
            counts = conn.execute(
                "SELECT (SELECT count(*) FROM report), "
                "(SELECT count(*) FROM report_revision), "
                "(SELECT count(*) FROM revision_column), "
                "(SELECT count(*) FROM report_draft), "
                "(SELECT count(*) FROM report_acl), "
                "(SELECT count(*) FROM git_export)"
            ).fetchone()
        assert imported == (
            "preview_report",
            connection[0],
            owner[0],
            None,
            revision["revision_no"],
            revision["sql_hash"],
            revision["param_contract_hash"],
            revision["schema_fingerprint"],
            revision["sql_text"],
        )
        assert counts == (1, 1, 2, 1, 1, 0)

        assert cli_main(command) != 0
        tampered = deepcopy(payload)
        tampered["report"]["slug"] = "tampered_hash"
        tampered["revision"]["sql_hash"] = "0" * 64
        bad_hash = tmp_path / "bad_hash.json"
        bad_hash.write_bytes(canonicalize(tampered).encode("utf-8"))
        assert cli_main([*command[:3], str(bad_hash), *command[4:]]) != 0

        for slug, key in (
            ("tampered_param_hash", "param_contract_hash"),
            ("tampered_schema_hash", "schema_fingerprint"),
        ):
            damaged = deepcopy(payload)
            damaged["report"]["slug"] = slug
            damaged["revision"][key] = "0" * 64
            path = tmp_path / f"{slug}.json"
            path.write_bytes(canonicalize(damaged).encode("utf-8"))
            assert cli_main([*command[:3], str(path), *command[4:]]) != 0

        noncanonical_sql = deepcopy(payload)
        noncanonical_sql["report"]["slug"] = "noncanonical_sql"
        noncanonical_sql["revision"]["sql_text"] += "\r\n"
        noncanonical_sql["revision"]["sql_hash"] = hashlib.sha256(
            noncanonical_sql["revision"]["sql_text"].encode("utf-8")
        ).hexdigest()
        bad_sql = tmp_path / "noncanonical_sql.json"
        bad_sql.write_bytes(canonicalize(noncanonical_sql).encode("utf-8"))
        assert cli_main([*command[:3], str(bad_sql), *command[4:]]) != 0

        broken = deepcopy(payload)
        broken["report"]["slug"] = "broken_link"
        broken["revision"]["columns"][0]["is_link_trigger"] = True
        broken["revision"]["links"] = [
            {
                "trigger_column": "id",
                "target_slug": "missing_target",
                "target_param_contract_hash": revision["param_contract_hash"],
                "mapping": {"missing_param": "id"},
                "label": "Missing target",
                "mode": "navigate",
            }
        ]
        bad_link = tmp_path / "bad_link.json"
        bad_link.write_bytes(canonicalize(broken).encode("utf-8"))
        assert cli_main([*command[:3], str(bad_link), *command[4:]]) != 0
        with psycopg.connect(target_url) as conn:
            after = conn.execute(
                "SELECT (SELECT count(*) FROM report), "
                "(SELECT count(*) FROM report_revision), "
                "(SELECT count(*) FROM revision_column), "
                "(SELECT count(*) FROM report_draft), "
                "(SELECT count(*) FROM report_acl), "
                "(SELECT count(*) FROM git_export)"
            ).fetchone()
        assert after == counts

        duplicated = deepcopy(payload)
        duplicated["report"]["slug"] = "duplicate_position"
        duplicated["revision"]["columns"][1]["position"] = duplicated["revision"][
            "columns"
        ][0]["position"]
        bad_columns = tmp_path / "bad_columns.json"
        bad_columns.write_bytes(canonicalize(duplicated).encode("utf-8"))
        assert cli_main([*command[:3], str(bad_columns), *command[4:]]) != 0
        with psycopg.connect(target_url) as conn:
            assert conn.execute("SELECT count(*) FROM report").fetchone() == (1,)

        target_sql = "SELECT :id AS id"
        target_hash = sha256_hex(
            {"parameters": [{"name": "id", "pg_type": "integer", "required": True}]}
        )
        with psycopg.connect(target_url) as conn:
            target = conn.execute(
                "INSERT INTO report (connection_id, slug, title, owner_id) "
                "VALUES (%s, 'linked_target', 'Linked target', %s) RETURNING id",
                (connection[0], owner[0]),
            ).fetchone()
            assert target is not None
            target_revision = conn.execute(
                "INSERT INTO report_revision (report_id, revision_no, "
                "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
                "bind_sql, visualization, sort_contract, budget, export_budget, "
                "export_allowed, param_contract_hash, schema_fingerprint, sealed_by) "
                "VALUES (%s, 1, 'linked-target', 1, %s, %s, %s, 'table', %s, %s, %s, "
                "false, %s, %s, %s) RETURNING id",
                (
                    target[0],
                    target_sql,
                    hashlib.sha256(target_sql.encode("utf-8")).hexdigest(),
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
                    owner[0],
                ),
            ).fetchone()
            assert target_revision is not None
            conn.execute(
                "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
                "required, position) VALUES (%s, 'id', 'integer', 'number', true, 0)",
                (target_revision[0],),
            )
            conn.execute(
                "UPDATE report SET published_revision_id = %s WHERE id = %s",
                (target_revision[0], target[0]),
            )

        linked = deepcopy(broken)
        linked["report"]["slug"] = "linked_report"
        linked["revision"]["links"][0]["target_slug"] = "linked_target"
        linked["revision"]["links"][0]["target_param_contract_hash"] = target_hash
        linked["revision"]["links"][0]["mapping"] = {"id": "id"}
        linked_file = tmp_path / "linked.json"
        linked_file.write_bytes(canonicalize(linked).encode("utf-8"))
        assert cli_main([*command[:3], str(linked_file), *command[4:]]) == 0
        with psycopg.connect(target_url) as conn:
            imported_link = conn.execute(
                "SELECT r.slug, t.slug, l.target_param_contract_hash, l.mapping "
                "FROM report r JOIN report_revision v ON v.report_id = r.id "
                "JOIN revision_link l ON l.revision_id = v.id "
                "JOIN report t ON t.id = l.target_report_id "
                "WHERE r.slug = 'linked_report'"
            ).fetchone()
        assert imported_link == (
            "linked_report",
            "linked_target",
            target_hash,
            {"id": "id"},
        )
        with psycopg.connect(target_url) as conn:
            linked_revision_id = conn.execute(
                "SELECT v.id FROM report r JOIN report_revision v ON v.report_id = r.id "
                "WHERE r.slug = 'linked_report'"
            ).fetchone()
        assert linked_revision_id is not None
        linked_export = tmp_path / "linked_export.json"
        assert (
            cli_main(
                [
                    "revisions",
                    "export",
                    "--slug",
                    "linked_report",
                    "--revision-id",
                    str(linked_revision_id[0]),
                    "--output",
                    str(linked_export),
                ]
            )
            == 0
        )
        assert linked_export.read_bytes() == linked_file.read_bytes()

        parameterized = deepcopy(payload)
        parameterized["report"]["slug"] = "parameterized_report"
        sql_text = "SELECT :limit::integer AS id, 'ok'::text AS note"
        parameterized["revision"]["sql_text"] = sql_text
        parameterized["revision"]["sql_hash"] = hashlib.sha256(
            sql_text.encode("utf-8")
        ).hexdigest()
        parameterized["revision"]["parameters"] = [
            {
                "name": "limit",
                "pg_type": "integer",
                "ui_type": "number",
                "required": False,
                "default_value": 2,
                "allowed_values": [1, 2],
                "sensitivity": "none",
                "position": 0,
            }
        ]
        parameterized["revision"]["param_contract_hash"] = sha256_hex(
            {"parameters": [{"name": "limit", "pg_type": "integer", "required": False}]}
        )
        parameterized_file = tmp_path / "parameterized.json"
        parameterized_file.write_bytes(canonicalize(parameterized).encode("utf-8"))
        assert cli_main([*command[:3], str(parameterized_file), *command[4:]]) == 0
        with psycopg.connect(target_url) as conn:
            imported_parameter = conn.execute(
                "SELECT v.id, v.bind_sql, p.name, p.default_value, p.allowed_values "
                "FROM report r JOIN report_revision v ON v.report_id = r.id "
                "JOIN revision_parameter p ON p.revision_id = v.id "
                "WHERE r.slug = 'parameterized_report'"
            ).fetchone()
        assert imported_parameter is not None
        assert imported_parameter[1:] == (
            "SELECT CAST(%(limit)s AS integer)::integer AS id, 'ok'::text AS note",
            "limit",
            2,
            [1, 2],
        )
        parameterized_export = tmp_path / "parameterized_export.json"
        assert (
            cli_main(
                [
                    "revisions",
                    "export",
                    "--slug",
                    "parameterized_report",
                    "--revision-id",
                    str(imported_parameter[0]),
                    "--output",
                    str(parameterized_export),
                ]
            )
            == 0
        )
        assert parameterized_export.read_bytes() == parameterized_file.read_bytes()

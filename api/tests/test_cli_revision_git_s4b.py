"""Admin CLI Git-format revision export and import."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from test_authoring_s4b_seal import _ready_draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.cli import main as cli_main
from sqlplus.jcs import canonicalize


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("S4A_PREVIEW_PASSWORD", _northwind_password())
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

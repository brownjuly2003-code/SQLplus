"""S12-DISC-01: raw sentinels reach no channel outside the allowed response.

A target error that quotes a PII value, a parameter value, an unexpected
exception after the first byte, a target NOTICE and a malformed
`SQLPLUS_DATABASE_URL` at startup: the sentinel stays out of the response,
the run row, `GET /runs/{trace_id}` and stdout and stderr of the process.
The only allowed echo is `details.name` of `invalid_parameter`: the
caller's own undeclared key.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import traceback
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
import test_target_grants_s12 as grants
from fastapi.testclient import TestClient
from pgutil import alembic_config, require_postgres, throwaway_database, upgrade_head
from test_export_s9a import _export, _login, _seed, _status, _user
from test_preview_s4a import _draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import TRACE_HEADER, create_app
from sqlplus.config import DATABASE_URL_VAR, SettingsError, load_settings

SENTINEL = "S12Disc01RawSentinel"
# libpq quotes the offending token of the first two in its own error.
MALFORMED = {
    "uri-bad-percent": f"postgresql://sqlplus:{SENTINEL}%zz@127.0.0.1:1/assist",
    "kv-bad-option": f"host=127.0.0.1 port=1 dbname=assist {SENTINEL}=x",
    "kv-missing-equals": f"host=127.0.0.1 port=1 dbname=assist password {SENTINEL}",
    "kv-unterminated": f"host=127.0.0.1 port=1 dbname=assist password='{SENTINEL}",
}
SETTINGS_LINE = (
    f"{DATABASE_URL_VAR} must be a libpq connection string: a postgresql:// URI "
    "(percent-encode reserved characters) or key=value pairs"
)

target = grants.target


def _failing_sql(fail_at: int) -> str:
    """Row `fail_at` fails on the target with a message that quotes the PII.

    random() keeps `v` above the sort, so the row fails when it is fetched.
    """
    return (
        f"SELECT n::integer AS id, ('{SENTINEL}-' || n)::text AS pii, "
        f"(CASE WHEN n = {fail_at} THEN '{SENTINEL}-' || n || "
        "(random() * 0)::integer::text ELSE n::text END)::integer AS v "
        "FROM generate_series(1, 1000) AS n ORDER BY id"
    )


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S9A", _northwind_password())
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url="https://testserver", raise_server_exceptions=False
    ) as value:
        yield value


def _viewer(db_url: str, slug: str, sql_text: str, **options: object) -> int:
    """A report of `disc-owner` that `disc-viewer` may view and export, no PII."""
    with psycopg.connect(db_url) as conn:
        users = dict(
            conn.execute(
                "SELECT login, id FROM app_user WHERE login IN "
                "('disc-owner', 'disc-viewer')"
            ).fetchall()
        )
    owner_id = users.get("disc-owner") or _user(db_url, "disc-owner", "author")
    viewer_id = users.get("disc-viewer") or _user(db_url, "disc-viewer")
    _seed(
        db_url,
        owner_id=owner_id,
        slug=slug,
        sql_text=sql_text,
        exporters=[viewer_id],
        **options,
    )
    return viewer_id


def _run(client: TestClient, slug: str, headers: dict[str, str], **body: object):
    return client.post(
        f"/api/v1/reports/{slug}/run",
        json={"parameters": {}, **body},
        headers=headers,
    )


def _records(response) -> list[dict[str, object]]:
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.content.splitlines()]


def _trace(response) -> str:
    return response.headers[TRACE_HEADER]


def _assert_nowhere(
    db_url: str,
    client: TestClient,
    capfd: pytest.CaptureFixture[str],
    responses: list,
) -> None:
    """No response body, run row, run status or process output has it."""
    for response in responses:
        assert SENTINEL.encode() not in response.content
        assert SENTINEL not in json.dumps(dict(response.headers))
        status = client.get(f"/api/v1/runs/{_trace(response)}")
        assert status.status_code == 200, status.text
        assert SENTINEL not in status.text
    with psycopg.connect(db_url) as conn:
        rows = conn.execute("SELECT row_to_json(run)::text FROM run").fetchall()
    assert len(rows) >= len(responses)
    assert not [row for row in rows if SENTINEL in row[0]]
    out, err = capfd.readouterr()
    assert SENTINEL not in out
    assert SENTINEL not in err


def test_target_error_quoting_pii_reaches_no_channel(
    db_url: str, client: TestClient, capfd: pytest.CaptureFixture[str]
) -> None:
    sensitivity = {"pii": "pii"}
    _viewer(db_url, "disc-first", _failing_sql(1), sensitivity=sensitivity)
    _viewer(db_url, "disc-later", _failing_sql(600), sensitivity=sensitivity)
    headers = _login(client, "disc-viewer")
    capfd.readouterr()
    # The view fails after its header: an error trailer.
    view = _run(client, "disc-first", headers)
    records = _records(view)
    assert [record["type"] for record in records] == ["header", "trailer"]
    assert records[-1]["error"]["error_class"] == "driver"
    # The export fails before its first byte: a JSON envelope.
    before = _export(client, "disc-first", headers)
    assert before.status_code == 502, before.text
    assert before.json()["error_class"] == "driver"
    # After the first byte: a partial file of masked rows.
    after = _export(client, "disc-later", headers)
    assert after.status_code == 200, after.text
    lines = after.content.decode("utf-8").split("\r\n")
    assert lines[0] == "id,pii,v"
    assert lines[1] == "1,***,1"
    assert len(lines) == 503 and lines[-1] == ""
    responses = [view, before, after]
    for response in responses:
        status = _status(client, response)
        assert (status["status"], status["error_class"]) == ("failed", "driver")
    _assert_nowhere(db_url, client, capfd, responses)


def test_preview_error_quoting_a_value_reaches_no_channel(
    db_url: str, client: TestClient, capfd: pytest.CaptureFixture[str]
) -> None:
    draft, headers = _draft(db_url, client, _failing_sql(1))
    capfd.readouterr()
    response = client.post(
        "/api/v1/reports/preview_report/preview",
        json={"version": draft["version"], "parameters": {}},
        headers=headers,
    )
    records = _records(response)
    assert [record["type"] for record in records] == ["header", "trailer"]
    assert records[-1]["error"]["error_class"] == "driver"
    _assert_nowhere(db_url, client, capfd, [response])


def test_parameter_values_reach_no_channel(
    db_url: str, client: TestClient, capfd: pytest.CaptureFixture[str]
) -> None:
    _viewer(
        db_url,
        "disc-params",
        "SELECT n::integer AS id FROM generate_series(1, :upto) AS n "
        "WHERE strpos(:needle, 'Raw') > 0",
        parameters=[("needle", "text"), ("upto", "integer")],
        samples={"needle": "x", "upto": 3},
    )
    headers = _login(client, "disc-viewer")
    capfd.readouterr()
    hit = {"needle": SENTINEL, "upto": 3}
    # The value selects the rows and is never projected.
    view = _run(client, "disc-params", headers, parameters=hit)
    assert [record["type"] for record in _records(view)] == [
        "header",
        "row",
        "row",
        "row",
        "trailer",
    ]
    export = _export(client, "disc-params", headers, parameters=hit)
    assert export.status_code == 200, export.text
    assert export.content == b"id\r\n1\r\n2\r\n3\r\n"
    rejected = _run(
        client, "disc-params", headers, parameters={"needle": "x", "upto": SENTINEL}
    )
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["error_class"] == "invalid_parameter"
    assert rejected.json()["details"] == {"name": "upto"}
    _assert_nowhere(db_url, client, capfd, [view, export, rejected])
    # An undeclared key is the caller's own input: only details.name echoes it.
    unknown = _run(client, "disc-params", headers, parameters={**hit, SENTINEL: 1})
    assert unknown.status_code == 400, unknown.text
    body = unknown.json()
    assert body["details"] == {"name": SENTINEL}
    del body["details"]
    assert SENTINEL not in json.dumps(body)
    status = client.get(f"/api/v1/runs/{_trace(unknown)}")
    assert (status.json()["status"], status.json()["error_class"]) == (
        "failed",
        "invalid_parameter",
    )
    assert SENTINEL not in status.text
    with psycopg.connect(db_url) as conn:
        rows = conn.execute("SELECT row_to_json(run)::text FROM run").fetchall()
    assert len(rows) == 4
    assert not [row for row in rows if SENTINEL in row[0]]
    out, err = capfd.readouterr()
    assert SENTINEL not in out + err


@pytest.mark.parametrize("kind", ["run", "export"])
def test_unexpected_error_after_the_first_byte_reaches_no_channel(
    db_url: str,
    client: TestClient,
    capfd: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    import sqlplus.execution.stream as stream_module

    def explode(self, row, count):
        raise RuntimeError(f"row {count}: {SENTINEL}")

    monkeypatch.setattr(stream_module.RunStream, "_row_record", explode)
    monkeypatch.setattr(stream_module.CsvStream, "_row_record", explode)
    _viewer(db_url, "disc-explode", "SELECT 1::integer AS id")
    headers = _login(client, "disc-viewer")
    capfd.readouterr()
    if kind == "run":
        response = _run(client, "disc-explode", headers)
        records = _records(response)
        assert [record["type"] for record in records] == ["header", "trailer"]
        assert records[-1]["error"]["error_class"] == "driver"
    else:
        response = _export(client, "disc-explode", headers)
        assert response.status_code == 200, response.text
        assert response.content == b"id\r\n"
    status = _status(client, response)
    assert (status["status"], status["error_class"]) == ("failed", "driver")
    _assert_nowhere(db_url, client, capfd, [response])


def test_target_notices_reach_no_process_output(
    target: dict[str, Any], capfd: pytest.CaptureFixture[str]
) -> None:
    # libpq's default notice processor prints to stderr; psycopg replaces it,
    # and SQLplus registers no notice handler on a target connection.
    seen: list[str] = []

    def collect(diagnostic: psycopg.errors.Diagnostic) -> None:
        seen.append(diagnostic.message_primary or "")

    async def steps(registry: Any, row: dict[str, object], _lease_pid: Any) -> None:
        async def load_row() -> dict[str, object]:
            return row

        async with registry.lease(int(row["id"]), load_row, timeout_s=5.0) as conn:
            conn.add_notice_handler(collect)
            try:
                await conn.execute(
                    f"DO $$BEGIN RAISE NOTICE '{SENTINEL} notice'; "
                    f"RAISE WARNING '{SENTINEL} warning'; END$$"
                )
            finally:
                conn.remove_notice_handler(collect)
            await conn.execute(f"DO $$BEGIN RAISE NOTICE '{SENTINEL} unseen'; END$$")

    capfd.readouterr()
    grants._registry_run(target, steps)
    assert seen == [f"{SENTINEL} notice", f"{SENTINEL} warning"]
    out, err = capfd.readouterr()
    assert SENTINEL not in out + err


@pytest.mark.parametrize("dsn", list(MALFORMED.values()), ids=list(MALFORMED))
def test_malformed_database_url_names_only_the_variable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dsn: str
) -> None:
    monkeypatch.setenv(DATABASE_URL_VAR, dsn)
    with pytest.raises(SettingsError) as raised:
        load_settings()
    assert raised.value.variable == DATABASE_URL_VAR
    assert str(raised.value) == SETTINGS_LINE
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    captured = capsys.readouterr()
    assert captured.err == SETTINGS_LINE + "\n"
    assert captured.out == ""


def test_serve_with_a_malformed_database_url_prints_no_part_of_it() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = os.environ.copy()
    env[DATABASE_URL_VAR] = MALFORMED["uri-bad-percent"]
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from sqlplus.cli import main; "
            "raise SystemExit(main(sys.argv[1:]))",
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=90,
        check=False,
    )
    assert completed.returncode == 1
    assert completed.stdout == ""
    assert completed.stderr.strip() == SETTINGS_LINE
    assert SENTINEL not in completed.stdout + completed.stderr


@pytest.mark.parametrize(
    "name", ["kv-bad-option", "kv-missing-equals", "kv-unterminated"]
)
def test_alembic_with_a_malformed_database_url_quotes_no_part_of_it(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from alembic import command

    monkeypatch.setenv(DATABASE_URL_VAR, MALFORMED[name])
    with pytest.raises(RuntimeError) as raised:
        command.upgrade(alembic_config(), "head")
    assert str(raised.value) == SETTINGS_LINE
    assert SENTINEL not in "".join(traceback.format_exception(raised.value))

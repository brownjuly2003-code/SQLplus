"""Closed presentation contract at draft, seal and Git import boundaries."""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from test_authoring_s4a_create import _put_body
from test_authoring_s4b_seal import _ready_draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.cli import main as cli_main
from sqlplus.jcs import canonicalize
from sqlplus.routes.authoring import PutDraftRequest

CHART = {"type": "bar", "x": "note", "y": "id", "series": None, "stacked": False}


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


def test_openapi_describes_closed_presentation_objects() -> None:
    document = create_app().openapi()
    operation = document["paths"]["/api/v1/reports/{slug}/draft"]["put"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert schema["properties"]["visualization"]["enum"] == ["table", "chart"]
    definitions = document["components"]["schemas"]
    assert "$defs" not in schema
    chart = definitions["ChartConfig"]
    assert set(chart["required"]) == set(CHART)
    assert set(chart["properties"]) == set(CHART)
    assert chart["additionalProperties"] is False
    assert chart["properties"]["type"]["enum"] == ["bar", "line"]
    assert chart["properties"]["stacked"]["type"] == "boolean"
    assert {value["type"] for value in chart["properties"]["series"]["anyOf"]} == {
        "string",
        "null",
    }
    for name, fields in (
        ("PlainFormat", {"kind"}),
        ("NumericFormat", {"kind", "decimals"}),
    ):
        assert set(definitions[name]["required"]) == fields
        assert set(definitions[name]["properties"]) == fields
        assert definitions[name]["additionalProperties"] is False
    decimals = definitions["NumericFormat"]["properties"]["decimals"]
    assert (decimals["type"], decimals["minimum"], decimals["maximum"]) == (
        "integer",
        0,
        6,
    )


def test_openapi_nested_presentation_references_resolve() -> None:
    document = create_app().openapi()
    references: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, dict):
            if "$ref" in value:
                references.append(value["$ref"])
            if "discriminator" in value:
                references.extend(value["discriminator"].get("mapping", {}).values())
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(document)
    assert any(reference.endswith("/ChartConfig") for reference in references)
    for reference in references:
        assert reference.startswith("#/"), reference
        target = document
        for part in reference[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            assert part in target, reference
            target = target[part]


def _body() -> dict:
    return {
        "version": 1,
        "sql_text": "SELECT 1::integer AS id, 'ok'::text AS note",
        "visualization": "table",
        "chart_config": deepcopy(CHART),
        "sort_contract": None,
        "budget": {},
        "export_budget": {},
        "export_allowed": False,
        "parameters": [],
        "columns": [
            {
                "name": name,
                "pg_type": pg_type,
                "label": name,
                "format": None,
                "visible": True,
                "sortable": True,
                "is_key": False,
                "is_link_trigger": False,
                "sensitivity": "none",
                "position": position,
            }
            for position, (name, pg_type) in enumerate(
                (("id", "integer"), ("note", "text"))
            )
        ],
        "links": [],
    }


@pytest.mark.parametrize(
    "config",
    [
        {},
        {key: value for key, value in CHART.items() if key != "series"},
        {key: value for key, value in CHART.items() if key != "stacked"},
        dict(CHART, type="pie"),
        dict(CHART, type=1),
        dict(CHART, x=1),
        dict(CHART, x="missing"),
        dict(CHART, y="note"),
        dict(CHART, series="missing"),
        dict(CHART, series=""),
        dict(CHART, series=[]),
        dict(CHART, stacked=1),
        dict(CHART, stacked="false"),
        dict(CHART, stacked=True),
        dict(CHART, formatter="function () { return 'unsafe' }"),
        dict(CHART, tooltip={"renderMode": "html"}),
        dict(CHART, title="unexpected"),
    ],
)
def test_draft_rejects_malformed_chart(config: dict) -> None:
    body = _body()
    body["chart_config"] = config
    with pytest.raises(ValidationError):
        PutDraftRequest.model_validate(body)


@pytest.mark.parametrize("visualization", ["pie", "TABLE", "", " table ", "chart"])
def test_draft_rejects_invalid_visualization(visualization: str) -> None:
    body = _body()
    body.update(visualization=visualization, chart_config=None)
    with pytest.raises(ValidationError):
        PutDraftRequest.model_validate(body)


@pytest.mark.parametrize("field", ["x", "y", "series"])
@pytest.mark.parametrize(
    "changes",
    [
        {"visible": False},
        {"sensitivity": "pii"},
        {"sensitivity": "secret"},
        {"pg_type": "integer[]"},
        {"pg_type": "jsonb"},
        {"pg_type": "bytea"},
    ],
)
def test_draft_rejects_unusable_chart_column(field: str, changes: dict) -> None:
    body = _body()
    body["chart_config"][field] = "id"
    body["columns"][0].update(changes)
    with pytest.raises(ValidationError):
        PutDraftRequest.model_validate(body)


@pytest.mark.parametrize(
    ("pg_type", "format_value"),
    [
        ("text", {}),
        ("text", {"kind": "html"}),
        ("text", {"kind": "text", "formatter": "unsafe"}),
        ("text", {"kind": "number", "decimals": 2}),
        ("integer", {"kind": "text"}),
        ("integer", {"kind": "number"}),
        ("integer", {"kind": "number", "decimals": True}),
        ("integer", {"kind": "number", "decimals": "2"}),
        ("integer", {"kind": "percent", "decimals": -1}),
        ("integer", {"kind": "percent", "decimals": 7}),
        ("integer", {"kind": "number", "decimals": 2, "currency": "USD"}),
        ("text", {"kind": "date"}),
        ("date", {"kind": "date", "pattern": "yyyy"}),
        ("date", {"kind": "datetime"}),
        ("timestamp", {"kind": "date"}),
        ("text", {"kind": "boolean"}),
        ("numeric[]", {"kind": "number", "decimals": 2}),
    ],
)
def test_draft_rejects_invalid_column_format(pg_type: str, format_value: dict) -> None:
    body = _body()
    body["chart_config"] = None
    body["columns"][0].update(pg_type=pg_type, format=format_value)
    with pytest.raises(ValidationError):
        PutDraftRequest.model_validate(body)


@pytest.mark.parametrize(
    ("pg_type", "format_value"),
    [
        ("jsonb[]", {"kind": "plain"}),
        ("text", {"kind": "text"}),
        ("varchar", {"kind": "text"}),
        ("uuid", {"kind": "text"}),
        ("bigint", {"kind": "number", "decimals": 0}),
        ("numeric", {"kind": "percent", "decimals": 6}),
        ("date", {"kind": "date"}),
        ("timestamp", {"kind": "datetime"}),
        ("timestamptz", {"kind": "datetime"}),
        ("boolean", {"kind": "boolean"}),
    ],
)
def test_draft_preserves_supported_formats(pg_type: str, format_value: dict) -> None:
    body = _body()
    body["chart_config"] = None
    body["columns"][0].update(pg_type=pg_type, format=format_value)
    assert PutDraftRequest.model_validate(body).model_dump() == body


@pytest.mark.parametrize("kind", ["bar", "line"])
@pytest.mark.parametrize("stacked", [False, True])
def test_draft_accepts_ref1_and_nullable_series(kind: str, stacked: bool) -> None:
    body = _body()
    body["columns"][0].update(name="sales_amount", pg_type="numeric")
    body["columns"][1].update(name="month", pg_type="date")
    body["columns"].append(
        dict(body["columns"][1], name="category_name", pg_type="varchar", position=2)
    )
    body["visualization"] = "chart"
    body["chart_config"] = {
        "type": kind,
        "x": "month",
        "y": "sales_amount",
        "series": "category_name",
        "stacked": stacked,
    }
    assert PutDraftRequest.model_validate(body).model_dump() == body
    body["chart_config"].update(series=None, stacked=False)
    assert PutDraftRequest.model_validate(body).model_dump() == body


def test_put_rejects_unknown_chart_fields_without_writing(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    body = _put_body(draft)
    body["chart_config"] = dict(CHART, tooltip={"renderMode": "html"})
    response = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert response.status_code == 400, response.text
    assert response.json()["error_class"] == "invalid_request"
    assert client.get("/api/v1/reports/preview_report/draft").json() == draft


@pytest.mark.parametrize("damage", ["unknown_key", "hidden", "pii", "format"])
def test_seal_rejects_injected_presentation_without_revision(
    db_url: str, client: TestClient, damage: str
) -> None:
    draft, headers = _ready_draft(db_url, client)
    config = dict(CHART)
    if damage == "unknown_key":
        config["formatter"] = "unsafe"
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report_draft SET chart_config = %s WHERE report_id = %s",
            (Jsonb(config), int(draft["report_id"])),
        )
        if damage == "hidden":
            conn.execute("UPDATE draft_column SET visible = false WHERE name = 'note'")
        elif damage == "pii":
            conn.execute(
                "UPDATE draft_column SET sensitivity = 'pii' WHERE name = 'id'"
            )
        elif damage == "format":
            conn.execute(
                "UPDATE draft_column SET format = %s WHERE name = 'note'",
                (Jsonb({"kind": "number", "decimals": 2}),),
            )
    response = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": draft["version"]},
        headers=dict(headers, **{"Idempotency-Key": "presentation-rejected"}),
    )
    assert response.status_code == 422, response.text
    assert response.json()["error_class"] == "sql_rejected"
    assert response.json()["details"]["message_key"] == "seal.invalid_presentation"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM report_revision").fetchone() == (0,)


def test_chart_and_formats_round_trip_and_invalid_git_import_is_atomic(
    db_url: str, client: TestClient, tmp_path: Path
) -> None:
    draft, headers = _ready_draft(db_url, client)
    body = _put_body(draft)
    body["chart_config"] = dict(CHART)
    body["columns"][0]["format"] = {"kind": "number", "decimals": 2}
    body["columns"][1]["format"] = {"kind": "text"}
    saved = client.put(
        "/api/v1/reports/preview_report/draft", json=body, headers=headers
    )
    assert saved.status_code == 200, saved.text
    sealed = client.post(
        "/api/v1/reports/preview_report/seal",
        json={"version": saved.json()["version"]},
        headers=dict(headers, **{"Idempotency-Key": "presentation-valid"}),
    )
    assert sealed.status_code == 201, sealed.text
    assert sealed.json()["chart_config"] == CHART
    assert [column["format"] for column in sealed.json()["columns"]] == [
        {"kind": "number", "decimals": 2},
        {"kind": "text"},
    ]
    source = tmp_path / "presentation.json"
    assert (
        cli_main(
            [
                "revisions",
                "export",
                "--slug",
                "preview_report",
                "--revision-id",
                sealed.json()["revision_id"],
                "--output",
                str(source),
            ]
        )
        == 0
    )
    payload = json.loads(source.read_bytes())
    command = [
        "revisions",
        "import",
        "--input",
        str(source),
        "--connection-id",
        draft["connection_id"],
        "--owner-id",
        draft["updated_by"],
    ]
    valid = deepcopy(payload)
    valid["report"]["slug"] = "presentation_copy"
    source.write_bytes(canonicalize(valid).encode("utf-8"))
    assert cli_main(command) == 0
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT v.chart_config FROM report_revision v "
            "JOIN report r ON r.id = v.report_id WHERE r.slug = 'presentation_copy'"
        ).fetchone() == (CHART,)
        before = conn.execute(
            "SELECT (SELECT count(*) FROM report), "
            "(SELECT count(*) FROM report_draft), "
            "(SELECT count(*) FROM report_revision)"
        ).fetchone()
    for damage in ("unknown_key", "missing_column", "pii", "format", "visualization"):
        invalid = deepcopy(payload)
        invalid["report"]["slug"] = f"bad_{damage}"
        revision = invalid["revision"]
        if damage == "unknown_key":
            revision["chart_config"]["formatter"] = "unsafe"
        elif damage == "missing_column":
            revision["chart_config"]["y"] = "missing"
        elif damage == "pii":
            revision["columns"][0]["sensitivity"] = "pii"
        elif damage == "format":
            revision["columns"][1]["format"] = {"kind": "number", "decimals": 2}
        else:
            revision["visualization"] = "pie"
        source.write_bytes(canonicalize(invalid).encode("utf-8"))
        assert cli_main(command) != 0, damage
    with psycopg.connect(db_url) as conn:
        assert (
            conn.execute(
                "SELECT (SELECT count(*) FROM report), "
                "(SELECT count(*) FROM report_draft), "
                "(SELECT count(*) FROM report_revision)"
            ).fetchone()
            == before
        )

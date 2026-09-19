"""S2a3: tools/openapi_diff.py compares app.openapi() with the API.md index."""

from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import openapi_diff  # noqa: E402


@pytest.fixture(scope="module")
def contract() -> dict:
    return openapi_diff.load_contract(REPO / "docs" / "API.md")


@pytest.fixture(scope="module")
def document() -> dict:
    return openapi_diff.build_openapi()


def test_current_app_equals_contract(contract: dict, document: dict) -> None:
    assert len(contract) == 51
    assert openapi_diff.diff(contract, openapi_diff.app_operations(document)) == []
    assert openapi_diff.check(contract, document) == []


def test_envelope_schema_without_a_field_is_reported(
    contract: dict, document: dict
) -> None:
    mutated = copy.deepcopy(document)
    envelope = mutated["components"]["schemas"]["ErrorEnvelope"]
    del envelope["properties"]["details"]
    envelope["required"].remove("details")
    assert openapi_diff.check(contract, mutated) == [
        "ErrorEnvelope: properties error_class, message, trace_id, "
        "expected details, error_class, message, trace_id",
        "ErrorEnvelope: required error_class, message, trace_id, "
        "expected details, error_class, message, trace_id",
    ]
    optional = copy.deepcopy(document)
    optional["components"]["schemas"]["ErrorEnvelope"]["required"].remove("message")
    assert openapi_diff.check(contract, optional) == [
        "ErrorEnvelope: required details, error_class, trace_id, "
        "expected details, error_class, message, trace_id",
    ]


def test_dropped_contract_row_is_reported(contract: dict, document: dict) -> None:
    mutated = dict(contract)
    del mutated[("GET", "/api/v1/runs/{trace_id}")]
    problems = openapi_diff.diff(mutated, openapi_diff.app_operations(document))
    assert problems == ["GET /api/v1/runs/{trace_id}: in the app, not in API.md"]


def test_dropped_route_and_changed_statuses_are_reported(
    contract: dict, document: dict
) -> None:
    mutated = copy.deepcopy(document)
    del mutated["paths"]["/api/v1/auth/me"]["get"]
    login = mutated["paths"]["/api/v1/auth/login"]["post"]["responses"]
    login["201"] = login.pop("200")
    ready = mutated["paths"]["/health/ready"]["get"]["responses"]
    ready["500"] = ready.pop("503")
    problems = openapi_diff.diff(contract, openapi_diff.app_operations(mutated))
    assert "GET /api/v1/auth/me: in API.md, not in the app" in problems
    assert any(p.startswith("POST /api/v1/auth/login: success") for p in problems)
    assert any(p.startswith("GET /health/ready: error statuses") for p in problems)
    assert len(problems) == 3


def test_error_response_without_envelope_schema_is_reported(
    contract: dict, document: dict
) -> None:
    mutated = copy.deepcopy(document)
    response = mutated["paths"]["/health/ready"]["get"]["responses"]["503"]
    response["content"] = {"application/json": {"schema": {}}}
    problems = openapi_diff.diff(contract, openapi_diff.app_operations(mutated))
    assert problems == ["GET /health/ready: 503 does not use ErrorEnvelope"]


def test_cli_clean_without_environment(tmp_path: Path) -> None:
    env = {
        key: value
        for key, value in __import__("os").environ.items()
        if not key.startswith("SQLPLUS_")
    }
    result = subprocess.run(
        [sys.executable, str(REPO / "tools" / "openapi_diff.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1] == "0 differences (51 operations)"


def test_cli_reports_differences(tmp_path: Path) -> None:
    source = (REPO / "docs" / "API.md").read_text(encoding="utf-8")
    row = "| GET | /api/v1/auth/me |"
    assert row in source
    lines = [line for line in source.splitlines() if not line.startswith(row)]
    mutated = tmp_path / "API.md"
    mutated.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(REPO / "tools" / "openapi_diff.py"), str(mutated)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 1
    assert "GET /api/v1/auth/me: in the app, not in API.md" in result.stdout
    assert result.stdout.strip().splitlines()[-1] == "1 differences (50 operations)"


def test_build_openapi_opens_no_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlplus.app

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("openapi_diff must not create the assist pool")

    monkeypatch.delenv("SQLPLUS_DATABASE_URL")
    monkeypatch.delenv("SQLPLUS_SECRET_KEY")
    monkeypatch.setattr(sqlplus.app, "create_assist_pool", forbidden)
    assert "/api/v1/runs/{trace_id}" in openapi_diff.build_openapi()["paths"]

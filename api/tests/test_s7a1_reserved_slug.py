"""S7a1: reserve the static editor route without rejecting neighbouring slugs."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_authoring_s4a_create import (
    _allow_connection,
    _connection,
    _create_body,
    _login,
    _user,
)
from test_authoring_s4a_create import client as client
from test_authoring_s4a_create import db_url as db_url

from sqlplus.routes.catalog import CreateReportRequest


@pytest.mark.parametrize("slug", ["news", "new-report"])
def test_valid_neighbouring_slugs_are_accepted(slug: str) -> None:
    assert CreateReportRequest(**_create_body(1, slug=slug)).slug == slug


@pytest.mark.parametrize("slug", ["new", "NEW", "New"])
def test_static_editor_slug_is_reserved(slug: str) -> None:
    with pytest.raises(ValidationError):
        CreateReportRequest(**_create_body(1, slug=slug))


def test_http_reservation_creates_no_report_and_valid_controls_reopen(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s7a1-owner", "author")
    connection_id = _connection(db_url)
    _allow_connection(db_url, connection_id, author_id)
    csrf = _login(client, "s7a1-owner")
    for slug in ("news", "new-report"):
        response = client.post(
            "/api/v1/reports",
            json=_create_body(connection_id, slug=slug),
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 201, response.text
        reopened = client.get(f"/api/v1/reports/{slug}/draft")
        assert reopened.status_code == 200, reopened.text
        assert reopened.json() == response.json()
    for slug in ("new", "NEW", "New"):
        response = client.post(
            "/api/v1/reports",
            json=_create_body(connection_id, slug=slug),
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 400, response.text
        assert response.json()["error_class"] == "invalid_request"
        assert response.json()["details"]["message_key"] == "request.invalid"
        with psycopg.connect(db_url) as conn:
            assert conn.execute(
                "SELECT count(*) FROM report WHERE lower(slug) = 'new'"
            ).fetchone() == (0,)

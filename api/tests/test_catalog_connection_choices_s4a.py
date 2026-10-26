"""S4a safe connection choices for the authoring create flow."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb

from sqlplus.app import create_app
from sqlplus.passwords import Passwords

PASSWORD = "s4a-choice-password"


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url="https://testserver", raise_server_exceptions=False
    ) as value:
        yield value


def _user(url: str, login: str, role: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _connection(url: str, name: str, *, active: bool = True) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username, "
            "secret_provider, secret_payload, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                name,
                "secret-host.example.test",
                "secret-database",
                "secret-user",
                "env",
                Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S4A_CHOICES"}),
                active,
            ),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _grant(url: str, connection_id: int, *, user_id: int | None = None) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, role, can_use) "
            "VALUES (%s, %s, %s, true)",
            (connection_id, user_id, "author" if user_id is None else None),
        )


def _login(client: TestClient, login: str) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text


def test_author_choices_are_safe_acl_filtered_and_keyset_paginated(
    db_url: str, client: TestClient
) -> None:
    author_id = _user(db_url, "s4a-choice-author", "author")
    _user(db_url, "s4a-choice-viewer", "viewer")
    _user(db_url, "s4a-choice-admin", "admin")
    ids = {
        name: _connection(db_url, name, active=name != "Inactive")
        for name in ("Gamma", "Alpha", "Data%", "beta", "zeta", "Hidden", "Inactive")
    }
    for name in ("Gamma", "Alpha", "Data%", "zeta", "Inactive"):
        _grant(db_url, ids[name], user_id=author_id)
    _grant(db_url, ids["beta"])

    assert client.get("/api/v1/connections").status_code == 401
    _login(client, "s4a-choice-author")
    expected = ["Alpha", "beta", "Data%", "Gamma", "zeta"]
    names: list[str] = []
    cursor = None
    for _ in range(4):
        params = {"limit": "2"}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get("/api/v1/connections", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        for item in page["items"]:
            assert set(item) == {"connection_id", "name"}
            assert item["connection_id"] == str(ids[item["name"]])
        names.extend(item["name"] for item in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    else:
        pytest.fail("connection choice cursor did not terminate")
    assert names == expected
    assert client.app.state.target_pools.connect_counter.attempts == 0

    literal = client.get("/api/v1/connections", params={"search": "%"})
    assert literal.status_code == 200, literal.text
    assert literal.json() == {
        "items": [{"connection_id": str(ids["Data%"]), "name": "Data%"}],
        "next_cursor": None,
    }
    first = client.get("/api/v1/connections", params={"limit": "2"}).json()
    for params in (
        {"limit": "2", "cursor": first["next_cursor"], "search": "a"},
        {"limit": "2", "cursor": str(first["next_cursor"]) + "x"},
        {"search": ""},
        {"limit": "0"},
        {"unknown": "1"},
        [("search", "a"), ("search", "b")],
    ):
        invalid = client.get("/api/v1/connections", params=params)
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["error_class"] == "invalid_request"

    _login(client, "s4a-choice-viewer")
    viewer = client.get("/api/v1/connections")
    assert viewer.status_code == 403
    assert viewer.json()["error_class"] == "denied"
    _login(client, "s4a-choice-admin")
    admin = client.get("/api/v1/connections")
    assert admin.status_code == 200, admin.text
    assert admin.json() == {"items": [], "next_cursor": None}

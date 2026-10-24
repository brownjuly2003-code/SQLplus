"""Enabled registry discovery: real PostgreSQL, roles and safe pagination."""

import psycopg
import pytest
import test_auth_session as base
from test_admin_runs_s10 import auth

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client
URL = "/api/v1/extensions"


@pytest.fixture
def author(db_url, client):
    base.add_user(db_url, "discovery.author", role="author")
    return auth(client, "discovery.author")


def seed(db_url, name, enabled=True):
    with psycopg.connect(db_url) as conn:
        return str(
            conn.execute(
                "INSERT INTO extension (kind,name,base_url,enabled) "
                "VALUES ('nl',%s,'https://private.example/provider',%s) RETURNING id",
                (name, enabled),
            ).fetchone()[0]
        )


def test_safe_sorted_pages_and_disable(db_url, client, author):
    beta = seed(db_url, "beta")
    alpha = seed(db_url, "Alpha")
    seed(db_url, "Hidden", False)
    response = client.get(URL, headers=author, params={"kind": "nl", "limit": 1})
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["items"] == [{"extension_id": alpha, "kind": "nl", "name": "Alpha"}]
    assert first["next_cursor"]
    params = {"kind": "nl", "cursor": first["next_cursor"], "limit": 10}
    second = client.get(URL, headers=author, params=params)
    assert second.json() == {
        "items": [{"extension_id": beta, "kind": "nl", "name": "beta"}],
        "next_cursor": None,
    }
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE extension SET enabled=false WHERE id=%s", (beta,))
    assert client.get(URL, headers=author, params=params).json() == {
        "items": [],
        "next_cursor": None,
    }
    assert "private.example" not in response.text + second.text
    assert (
        client.get(
            URL, headers=author, params={"cursor": first["next_cursor"]}
        ).status_code
        == 400
    )
    params["cursor"] += "x"
    assert client.get(URL, headers=author, params=params).status_code == 400


def test_roles_and_empty_registry(db_url, client, author):
    assert client.get(URL, headers=author).json() == {"items": [], "next_cursor": None}
    base.add_user(db_url, "discovery.admin", role="admin")
    assert client.get(URL, headers=auth(client, "discovery.admin")).status_code == 200
    base.add_user(db_url, "discovery.viewer", role="viewer")
    assert client.get(URL, headers=auth(client, "discovery.viewer")).status_code == 403
    client.cookies.clear()
    assert client.get(URL).status_code == 401


@pytest.mark.parametrize(
    "query",
    [
        "kind=other",
        "kind=",
        "kind=nl&kind=nl",
        "limit=0",
        "limit=101",
        "limit=-1",
        "limit=true",
        "limit=1&limit=2",
        "cursor=",
        "cursor=forged",
        "enabled=true",
        "auth_ref=secret",
    ],
)
def test_invalid_query(client, author, query):
    assert client.get(f"{URL}?{query}", headers=author).status_code == 400

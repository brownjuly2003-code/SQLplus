"""S10 extension admission and core isolation without the optional X1 adapter."""

from datetime import timedelta

import psycopg
import pytest
import test_auth_session as base
from test_admin_runs_s10 import auth
from test_authoring_s4a_create import _allow_connection, _connection, _create_body
from test_extensions_discovery_s10 import seed

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client
URL = "/api/ext/nl/v1/ask"


@pytest.fixture
def setup(db_url, client):
    user = base.add_user(db_url, "ask.author", role="author")
    connection = _connection(db_url)
    _allow_connection(db_url, connection, user)
    headers = auth(client, "ask.author")
    body = {
        "extension_name": "NL SQL",
        "question": "private-question-sentinel",
        "connection_id": str(connection),
    }
    return user, connection, headers, body


def test_registry_states_and_core_health(db_url, client, app, setup, capsys):
    _, _, headers, body = setup
    for enabled, reason in [
        (None, "not_configured"),
        (False, "disabled"),
        (True, "unreachable"),
    ]:
        if enabled is False:
            seed(db_url, "NL SQL", False)
        elif enabled:
            with psycopg.connect(db_url) as conn:
                conn.execute("UPDATE extension SET enabled=true")
        response = client.post(
            URL, headers=headers, json={**body, "extension_name": "nl sql"}
        )
        assert response.status_code == 503, response.text
        assert response.json()["error_class"] == "extension_unavailable"
        assert response.json()["details"]["reason"] == reason
        assert "private-question-sentinel" not in response.text
        assert client.get("/api/v1/reports", headers=headers).status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert base.fetch(db_url, "SELECT count(*) FROM run")[0][0] == 0
    assert app.state.target_pools.connect_counter.attempts == 0
    assert "private-question-sentinel" not in capsys.readouterr().out
    unknown = client.post("/api/ext/unknown/v1/ask", headers=headers, json=body)
    assert unknown.status_code == 503
    assert unknown.json()["details"]["reason"] == "not_configured"


def test_role_csrf_and_connection_guards(db_url, client, app, setup, clock):
    user, connection, headers, body = setup
    before = base.fetch(
        db_url,
        "SELECT last_seen_at,idle_expires_at FROM session WHERE user_id=%s",
        (user,),
    )
    clock.advance(timedelta(minutes=2))
    assert (
        client.post(URL, headers={"Cookie": headers["Cookie"]}, json=body).json()[
            "error_class"
        ]
        == "csrf"
    )
    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM connection_acl WHERE connection_id=%s", (connection,))
    denied = client.post(URL, headers=headers, json=body)
    assert denied.status_code == 403 and denied.json()["error_class"] == "denied"
    assert (
        base.fetch(
            db_url,
            "SELECT last_seen_at,idle_expires_at FROM session WHERE user_id=%s",
            (user,),
        )
        == before
    )
    for role in ("viewer", "admin"):
        base.add_user(db_url, f"ask.{role}", role=role)
        assert (
            client.post(URL, headers=auth(client, f"ask.{role}"), json=body).status_code
            == 403
        )
    _allow_connection(db_url, connection, user)
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE connection SET is_active=false WHERE id=%s", (connection,))
    assert client.post(URL, headers=headers, json=body).status_code == 403
    client.cookies.clear()
    assert client.post(URL, json=body).status_code == 401
    assert app.state.target_pools.connect_counter.attempts == 0


def test_draft_acl_version_and_connection_match(db_url, client, setup):
    user, connection, headers, body = setup
    created = client.post(
        "/api/v1/reports", headers=headers, json=_create_body(connection)
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    context = {**body, "report_slug": draft["slug"], "draft_version": draft["version"]}
    assert client.post(URL, headers=headers, json=context).status_code == 503
    assert (
        client.post(
            URL,
            headers=headers,
            json={**context, "draft_version": draft["version"] + 1},
        ).status_code
        == 400
    )
    assert (
        client.post(
            URL,
            headers=headers,
            json={**context, "connection_id": "9223372036854775807"},
        ).status_code
        == 400
    )
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE report_acl SET can_edit=false WHERE user_id=%s", (user,))
    assert client.post(URL, headers=headers, json=context).status_code == 403
    assert (
        client.post(
            URL, headers=headers, json={**context, "report_slug": "missing"}
        ).status_code
        == 404
    )
    assert base.fetch(db_url, "SELECT count(*) FROM run")[0][0] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"question": ""},
        {"question": "я" * 32769},
        {"question": None},
        {"extension_name": ""},
        {"extension_name": "x" * 257},
        {"connection_id": 1},
        {"connection_id": "01"},
        {"connection_id": "9223372036854775808"},
        {"report_slug": "sales"},
        {"draft_version": 1},
        {"report_slug": "bad/slug", "draft_version": 1},
        {"report_slug": "sales", "draft_version": True},
        {"report_slug": "sales", "draft_version": 0},
        {"report_slug": None, "draft_version": 1},
        {"base_url": "https://attacker.example"},
    ],
)
def test_invalid_request(client, setup, changes):
    _, _, headers, body = setup
    assert (
        client.post(URL, headers=headers, json={**body, **changes}).status_code == 400
    )


def test_utf8_boundary_and_null_context(client, setup):
    _, _, headers, body = setup
    assert (
        client.post(
            URL, headers=headers, json={**body, "question": "я" * 32768}
        ).status_code
        == 503
    )
    assert (
        client.post(
            URL,
            headers=headers,
            json={**body, "report_slug": None, "draft_version": None},
        ).status_code
        == 503
    )
    assert (
        client.post("/api/ext/Bad/v1/ask", headers=headers, json=body).status_code
        == 404
    )

"""Admin extension registry, encrypted credentials and discovery integration."""

import json

import psycopg
import pytest
import test_auth_session as base
from test_admin_runs_s10 import auth

from sqlplus.secrets import Keyring
from sqlplus.secrets import open as open_secret

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client
URL = "/api/v1/admin/extensions"
BODY = {
    "kind": "nl",
    "name": "NL SQL",
    "base_url": "https://provider.example/api?mode=1#fragment",
}
AUTH = {"type": "bearer", "token": "test-bearer-must-stay-private"}


@pytest.fixture
def admin(db_url, client):
    base.add_user(db_url, "extensions.admin", role="admin")
    return auth(client, "extensions.admin")


def test_crud_secret_and_discovery(db_url, client, app, admin, capsys):
    response = client.post(
        URL, headers=admin, json={**BODY, "name": " NL SQL ", "auth": AUTH}
    )
    assert response.status_code == 201, response.text
    created = response.json()
    identifier = created["extension_id"]
    expected = {
        "extension_id": identifier,
        **BODY,
        "enabled": False,
        "auth_configured": True,
    }
    assert created == expected
    envelope = base.fetch(
        db_url, "SELECT auth_ref FROM extension WHERE id=%s", (identifier,)
    )[0][0]
    assert AUTH["token"] not in json.dumps(envelope)
    assert (
        open_secret(
            Keyring.from_settings(app.state.settings),
            "extension",
            int(identifier),
            "auth_ref",
            envelope,
        )
        == AUTH
    )
    path = f"{URL}/{identifier}"
    assert client.get(path, headers=admin).json() == expected
    assert client.get("/api/v1/extensions", headers=admin).json()["items"] == []
    assert client.patch(path, headers=admin, json={"enabled": True}).status_code == 200
    assert client.get("/api/v1/extensions", headers=admin).json()["items"] == [
        {"extension_id": identifier, "kind": "nl", "name": BODY["name"]}
    ]
    assert client.delete(path, headers=admin).status_code == 409
    changed = client.patch(
        path,
        headers=admin,
        json={"auth": {**AUTH, "token": "replacement"}, "name": "Renamed"},
    )
    assert changed.status_code == 200
    envelope = base.fetch(
        db_url, "SELECT auth_ref FROM extension WHERE id=%s", (identifier,)
    )[0][0]
    assert (
        open_secret(
            Keyring.from_settings(app.state.settings),
            "extension",
            int(identifier),
            "auth_ref",
            envelope,
        )["token"]
        == "replacement"
    )
    cleared = client.patch(path, headers=admin, json={"auth": None, "enabled": False})
    assert cleared.status_code == 200
    assert cleared.json()["auth_configured"] is False
    assert (
        base.fetch(db_url, "SELECT auth_ref FROM extension WHERE id=%s", (identifier,))[
            0
        ][0]
        is None
    )
    deleted = client.delete(path, headers=admin)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.get(path, headers=admin).status_code == 404
    assert client.patch(path, headers=admin, json={"enabled": True}).status_code == 404
    assert client.delete(path, headers=admin).status_code == 404
    assert AUTH["token"] not in capsys.readouterr().out


def test_conflicts_and_pages(client, admin):
    for name, enabled in [("beta", True), ("Alpha", True), ("Hidden", False)]:
        assert (
            client.post(
                URL, headers=admin, json={**BODY, "name": name, "enabled": enabled}
            ).status_code
            == 201
        )
    duplicate = client.post(URL, headers=admin, json={**BODY, "name": "ALPHA"})
    assert duplicate.status_code == 409
    first = client.get(
        URL, headers=admin, params={"enabled": "true", "limit": 1}
    ).json()
    assert [row["name"] for row in first["items"]] == ["Alpha"]
    cursor = first["next_cursor"]
    second = client.get(
        URL, headers=admin, params={"enabled": "true", "cursor": cursor}
    ).json()
    assert [row["name"] for row in second["items"]] == ["beta"]
    assert second["next_cursor"] is None
    path = f"{URL}/{second['items'][0]['extension_id']}"
    assert (
        client.patch(
            path, headers=admin, json={"name": "alpha", "enabled": False}
        ).status_code
        == 409
    )
    assert client.get(path, headers=admin).json()["enabled"] is True
    assert client.get(URL, headers=admin, params={"cursor": cursor}).status_code == 400
    assert (
        client.get(
            URL, headers=admin, params={"enabled": "true", "cursor": cursor + "x"}
        ).status_code
        == 400
    )
    assert len(client.get(URL, headers=admin).json()["items"]) == 3


@pytest.mark.parametrize(
    "value",
    [
        "https://",
        "https:///path",
        "ftp://host",
        "https://@host",
        "https://user:pass@host",
        "https://host:bad",
        "https://host/a b",
        "https://host/\npath",
    ],
)
def test_invalid_urls_never_written(db_url, client, admin, value):
    response = client.post(URL, headers=admin, json={**BODY, "base_url": value})
    assert response.status_code == 400
    assert base.fetch(db_url, "SELECT count(*) FROM extension")[0][0] == 0


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"kind": "nl"},
        {"name": None},
        {"name": " "},
        {"name": "x" * 257},
        {"base_url": None},
        {"base_url": "https://@host"},
        {"enabled": "true"},
        {"enabled": None},
        {"auth": {}},
        {"auth": {"type": "basic", "token": "x"}},
        {"auth": {"type": "bearer", "token": ""}},
        {"auth": {**AUTH, "extra": "x"}},
    ],
)
def test_invalid_patch_is_atomic(client, admin, patch):
    created = client.post(URL, headers=admin, json=BODY).json()
    path = f"{URL}/{created['extension_id']}"
    assert client.patch(path, headers=admin, json=patch).status_code == 400
    assert client.get(path, headers=admin).json() == created


@pytest.mark.parametrize(
    "query",
    [
        "enabled=1",
        "enabled=",
        "enabled=true&enabled=false",
        "limit=0",
        "limit=101",
        "limit=x",
        "cursor=",
        "kind=nl",
    ],
)
def test_invalid_list(client, admin, query):
    assert client.get(f"{URL}?{query}", headers=admin).status_code == 400


def test_guards(db_url, client, admin):
    for method, path in [
        ("GET", URL),
        ("POST", URL),
        ("GET", URL + "/1"),
        ("PATCH", URL + "/1"),
        ("DELETE", URL + "/1"),
    ]:
        if method in {"POST", "PATCH", "DELETE"}:
            assert (
                client.request(
                    method, path, headers={"Cookie": admin["Cookie"]}, json=BODY
                ).status_code
                == 403
            )
        for role in ("author", "viewer"):
            login = f"{method}.{role}.{path.endswith('/1')}"
            base.add_user(db_url, login, role=role)
            assert (
                client.request(
                    method, path, headers=auth(client, login), json=BODY
                ).status_code
                == 403
            )
        client.cookies.clear()
        assert client.request(method, path, json=BODY).status_code == 401


def test_stale_key_version_refuses_secret_changes(db_url, client, admin):
    created = client.post(URL, headers=admin, json={**BODY, "auth": AUTH}).json()
    identifier = created["extension_id"]
    path = f"{URL}/{identifier}"
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE extension SET auth_ref=jsonb_set(auth_ref,'{key_version}','2') WHERE id=%s",
            (identifier,),
        )
    before = base.fetch(
        db_url, "SELECT name,auth_ref FROM extension WHERE id=%s", (identifier,)
    )
    for credential in (None, AUTH):
        response = client.patch(
            path, headers=admin, json={"name": "Must not persist", "auth": credential}
        )
        assert response.status_code == 503
        assert (
            base.fetch(
                db_url, "SELECT name,auth_ref FROM extension WHERE id=%s", (identifier,)
            )
            == before
        )
    assert (
        client.post(
            URL, headers=admin, json={**BODY, "name": "New", "auth": AUTH}
        ).status_code
        == 503
    )
    assert base.fetch(db_url, "SELECT count(*) FROM extension")[0][0] == 1
    assert client.patch(path, headers=admin, json={"enabled": True}).status_code == 200


def test_duplicate_json_rejected_without_secret_leak(db_url, client, admin, capsys):
    response = client.post(
        URL,
        headers={**admin, "Content-Type": "application/json"},
        content='{"kind":"nl","name":"a","name":"b","base_url":"https://host","auth":{"type":"bearer","token":"private-duplicate-body"}}',
    )
    assert response.status_code == 400
    assert base.fetch(db_url, "SELECT count(*) FROM extension")[0][0] == 0
    assert "private-duplicate-body" not in response.text + capsys.readouterr().out

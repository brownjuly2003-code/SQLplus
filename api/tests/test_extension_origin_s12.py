"""Review 2026-10-24, finding 8: an extension token never follows a new origin.

A PATCH that moves `base_url` of a row with a stored token to another scheme,
host or port names a new token or clears it; without `auth` it is refused
with `extension.auth_required` and nothing is written. Another path or query
on the same origin keeps the token.
"""

import psycopg
import pytest
import test_auth_session as base
from test_admin_extensions_s10 import AUTH, BODY, URL
from test_admin_runs_s10 import auth

from sqlplus.secrets import Keyring
from sqlplus.secrets import open as open_secret

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ROW = "SELECT name, base_url, enabled, auth_ref FROM extension WHERE id=%s"


@pytest.fixture
def admin(db_url, client):
    base.add_user(db_url, "origin.admin", role="admin")
    return auth(client, "origin.admin")


def _create(client, admin, **body):
    response = client.post(URL, headers=admin, json={**BODY, **body})
    assert response.status_code == 201, response.text
    return f"{URL}/{response.json()['extension_id']}", response.json()


def _token(app, db_url, path):
    identifier = int(path.rsplit("/", 1)[1])
    envelope = base.fetch(db_url, ROW, (identifier,))[0][3]
    return open_secret(
        Keyring.from_settings(app.state.settings),
        "extension",
        identifier,
        "auth_ref",
        envelope,
    )["token"]


@pytest.mark.parametrize(
    "base_url",
    [
        "https://other.example/api?mode=1",
        "http://provider.example/api?mode=1",
        "http://provider.example:443/api?mode=1",
        "https://provider.example:8443/api?mode=1",
        "https://provider.example./api?mode=1",
        "https://sub.provider.example/api?mode=1",
    ],
)
def test_new_origin_without_auth_is_refused(db_url, client, admin, base_url):
    path, created = _create(client, admin, auth=AUTH)
    identifier = int(created["extension_id"])
    before = base.fetch(db_url, ROW, (identifier,))
    for patch in (
        {"base_url": base_url},
        {"base_url": base_url, "name": "Must not persist", "enabled": True},
    ):
        response = client.patch(path, headers=admin, json=patch)
        assert response.status_code == 400, response.text
        assert response.json()["error_class"] == "invalid_request"
        assert response.json()["details"] == {"message_key": "extension.auth_required"}
        assert AUTH["token"] not in response.text
        assert base.fetch(db_url, ROW, (identifier,)) == before
    assert client.get(path, headers=admin).json() == created


@pytest.mark.parametrize(
    "base_url",
    [
        BODY["base_url"],
        "https://provider.example/other",
        "https://provider.example/api?mode=2",
        "https://provider.example:443/api",
        "https://PROVIDER.example/api",
    ],
)
def test_same_origin_keeps_the_token(app, db_url, client, admin, base_url):
    path, created = _create(client, admin, auth=AUTH)
    response = client.patch(path, headers=admin, json={"base_url": base_url})
    assert response.status_code == 200, response.text
    assert response.json() == {**created, "base_url": base_url}
    assert _token(app, db_url, path) == AUTH["token"]


def test_new_origin_with_auth_or_without_a_stored_token(app, db_url, client, admin):
    moved = "https://other.example/api"
    path, _ = _create(client, admin, auth=AUTH)
    replaced = client.patch(
        path,
        headers=admin,
        json={"base_url": moved, "auth": {**AUTH, "token": "for-the-new-origin"}},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["base_url"] == moved
    assert _token(app, db_url, path) == "for-the-new-origin"

    path, _ = _create(client, admin, auth=AUTH, name="Cleared")
    cleared = client.patch(path, headers=admin, json={"base_url": moved, "auth": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["auth_configured"] is False
    identifier = int(path.rsplit("/", 1)[1])
    assert base.fetch(db_url, ROW, (identifier,))[0][1:] == (moved, False, None)

    # No token is stored, so none can follow the row.
    path, _ = _create(client, admin, name="Tokenless")
    tokenless = client.patch(path, headers=admin, json={"base_url": moved})
    assert tokenless.status_code == 200, tokenless.text
    assert tokenless.json()["auth_configured"] is False


def test_stored_url_that_does_not_parse_counts_as_another_origin(
    app, db_url, client, admin
):
    path, created = _create(client, admin, auth=AUTH)
    identifier = int(created["extension_id"])
    with psycopg.connect(db_url) as conn:
        # The CHECK of the column takes it; the API never wrote it.
        conn.execute(
            "UPDATE extension SET base_url='https://provider.example:bad/api'"
            " WHERE id=%s",
            (identifier,),
        )
    before = base.fetch(db_url, ROW, (identifier,))
    response = client.patch(path, headers=admin, json={"base_url": BODY["base_url"]})
    assert response.status_code == 400, response.text
    assert response.json()["details"] == {"message_key": "extension.auth_required"}
    assert base.fetch(db_url, ROW, (identifier,)) == before
    renamed = client.patch(path, headers=admin, json={"name": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    assert _token(app, db_url, path) == AUTH["token"]

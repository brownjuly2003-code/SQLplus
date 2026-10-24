"""S10 users: real PostgreSQL CRUD, guards, keysets and reset lifecycle."""

from __future__ import annotations

import json
from datetime import timedelta
from urllib.parse import unquote, urlsplit

import pytest
import test_auth_session as base

from sqlplus.clock import rfc3339

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

USERS = "/api/v1/admin/users"
PASSWORD = "s10-temporary-password-Ωmega"
FIELDS = {
    "user_id",
    "login",
    "display_name",
    "role",
    "is_active",
    "failed_attempts",
    "locked_until",
    "password_changed_at",
    "created_at",
}


def auth(client, login):
    response = base.do_login(client, login)
    assert response.status_code == 200
    return {
        "Cookie": f"__Host-sqlplus_session={base.issued_cookie(response)}",
        "X-CSRF-Token": response.json()["csrf_token"],
    }


@pytest.fixture
def admin(db_url, client):
    base.add_user(db_url, "root.s10", role="admin")
    return auth(client, "root.s10")


def create(client, headers, **changes):
    body = {
        "login": "Created.S10",
        "display_name": "Новый пользователь",
        "role": "viewer",
        "temporary_password": PASSWORD,
    }
    body.update(changes)
    return client.post(USERS, headers=headers, json=body)


def test_create_list_login_and_case_insensitive_conflict(db_url, client, admin, capsys):
    response = create(client, admin)
    assert response.status_code == 201, response.text
    user = response.json()
    assert set(user) == FIELDS
    assert user["role"] == "viewer" and user["is_active"] is True
    assert user["failed_attempts"] == 0 and user["locked_until"] is None
    assert isinstance(user["user_id"], str)
    for field in ("password_changed_at", "created_at"):
        assert base.TS_RE.fullmatch(user[field])
    listed = client.get(USERS, headers=admin, params={"search": "CREATED"})
    assert listed.status_code == 200
    assert listed.json() == {"items": [user], "next_cursor": None}
    encoded = base.fetch(
        db_url,
        "SELECT password_hash FROM app_user WHERE id=%s",
        (int(user["user_id"]),),
    )[0][0]
    assert encoded.startswith("$argon2id$")
    assert base.do_login(client, "created.s10", PASSWORD).status_code == 200
    base.assert_envelope(create(client, admin, login="created.s10"), 409, "conflict")
    assert PASSWORD not in response.text + listed.text + capsys.readouterr().out
    assert encoded not in response.text + listed.text


@pytest.mark.parametrize(
    "changes",
    [
        {"login": ""},
        {"login": " leading"},
        {"login": "x" * 129},
        {"display_name": " "},
        {"display_name": "x" * 257},
        {"role": "owner"},
        {"temporary_password": "x" * 14},
        {"temporary_password": "x" * 1025},
        {"temporary_password": None},
        {"temporary_password": 123456789012345},
        {"is_active": False},
        {"login": "x\x00y"},
    ],
)
def test_invalid_create_does_not_write(db_url, client, admin, changes):
    base.assert_envelope(create(client, admin, **changes), 400, "invalid_request")
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 1


def test_user_keysets_filters_and_literal_search(db_url, client, admin):
    for login, role, active in [
        ("alpha", "viewer", True),
        ("Beta", "viewer", True),
        ("гамма", "viewer", False),
        ("x_%", "author", True),
    ]:
        base.add_user(db_url, login, role=role, active=active)
    first = client.get(USERS, headers=admin, params={"role": "viewer", "limit": 1})
    assert first.status_code == 200
    assert [u["login"] for u in first.json()["items"]] == ["alpha"]
    cursor = first.json()["next_cursor"]
    second = client.get(
        USERS, headers=admin, params={"role": "viewer", "limit": 2, "cursor": cursor}
    )
    assert [u["login"] for u in second.json()["items"]] == ["Beta", "гамма"]
    assert second.json()["next_cursor"] is None
    for params in (
        {"cursor": cursor},
        {"role": "author", "cursor": cursor},
        {"role": "viewer", "cursor": cursor + "x"},
    ):
        base.assert_envelope(
            client.get(USERS, headers=admin, params=params), 400, "invalid_request"
        )
    for params, expected in [
        ({"search": "_%"}, ["x_%"]),
        ({"search": "ГАММА"}, ["гамма"]),
        ({"is_active": "false"}, ["гамма"]),
        ({"role": "viewer", "is_active": "true"}, ["alpha", "Beta"]),
    ]:
        response = client.get(USERS, headers=admin, params=params)
        assert response.status_code == 200
        assert [u["login"] for u in response.json()["items"]] == expected
    with_name = client.get(USERS, headers=admin, params={"search": "EXAMPLE"})
    assert len(with_name.json()["items"]) == 5


@pytest.mark.parametrize(
    "query",
    [
        "role=owner",
        "role=viewer&role=author",
        "is_active=1",
        "limit=0",
        "limit=101",
        "search=",
        "cursor=",
        "unexpected=1",
        "limit=1&limit=2",
        "search=%00",
        "limit=" + "9" * 500,
    ],
)
def test_list_rejects_invalid_query(client, admin, query):
    base.assert_envelope(
        client.get(USERS + "?" + query, headers=admin), 400, "invalid_request"
    )


def test_patch_revokes_only_when_required(db_url, client, admin, clock):
    user_id = base.add_user(db_url, "target")
    target = auth(client, "target")
    path = f"{USERS}/{user_id}"
    clock.advance(timedelta(seconds=1))
    response = client.patch(
        path,
        headers=admin,
        json={"display_name": "Новое имя", "role": "author", "is_active": True},
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "Новое имя"
    assert set(response.json()) == FIELDS
    assert client.get(base.ME, headers=target).status_code == 200
    response = client.patch(path, headers=admin, json={"role": "viewer"})
    assert response.status_code == 200 and response.json()["role"] == "viewer"
    assert client.get(base.ME, headers=target).status_code == 401
    target = auth(client, "target")
    assert (
        client.patch(path, headers=admin, json={"is_active": False}).status_code == 200
    )
    assert client.get(base.ME, headers=target).status_code == 401
    assert (
        client.patch(path, headers=admin, json={"is_active": True}).status_code == 200
    )
    assert client.get(base.ME, headers=target).status_code == 401
    assert base.do_login(client, "target").status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"role": None},
        {"is_active": 0},
        {"display_name": None},
        {"display_name": " "},
        {"role": "root"},
        {"login": "new"},
        {"temporary_password": PASSWORD},
    ],
)
def test_invalid_patch_preserves_user(db_url, client, admin, body):
    user_id = base.add_user(db_url, "target")
    before = base.fetch(db_url, "SELECT * FROM app_user WHERE id=%s", (user_id,))
    base.assert_envelope(
        client.patch(f"{USERS}/{user_id}", headers=admin, json=body),
        400,
        "invalid_request",
    )
    assert (
        base.fetch(db_url, "SELECT * FROM app_user WHERE id=%s", (user_id,)) == before
    )


@pytest.mark.parametrize("role", ["author", "viewer"])
def test_guards_precede_body_and_lookup(db_url, client, role):
    base.add_user(db_url, "actor", role=role)
    actor = auth(client, "actor")
    for method, path in [
        ("GET", USERS),
        ("POST", USERS),
        ("PATCH", USERS + "/999999"),
        ("POST", USERS + "/999999/reset-link"),
    ]:
        for headers, status, error in [
            ({}, 401, "unauthenticated"),
            (actor, 403, "denied"),
        ]:
            base.assert_envelope(
                client.request(method, path, headers=headers, json={}), status, error
            )
        if method != "GET":
            base.assert_envelope(
                client.request(
                    method, path, headers={"Cookie": actor["Cookie"]}, json={}
                ),
                403,
                "csrf",
            )
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 1


def test_reset_link_is_one_time_safe_and_revokes_sessions(
    db_url, client, admin, app, clock, capsys
):
    app.state.settings = app.state.settings.model_copy(
        update={"public_origin": "https://reports.example.test"}
    )
    user_id = base.add_user(db_url, "target")
    target = auth(client, "target")
    response = client.post(f"{USERS}/{user_id}/reset-link", headers=admin, json={})
    assert response.status_code == 201, response.text
    assert set(response.json()) == {"reset_url", "expires_at"}
    url = urlsplit(response.json()["reset_url"])
    assert (url.scheme, url.netloc, url.path, url.query) == (
        "https",
        "reports.example.test",
        "/login",
        "",
    )
    assert url.fragment.startswith("reset_token=")
    token = unquote(url.fragment.removeprefix("reset_token="))
    expected = (clock() + timedelta(seconds=900)).replace(microsecond=0)
    assert response.json()["expires_at"] == rfc3339(expected)
    assert client.get(base.ME, headers=target).status_code == 200
    reset_body = {"token": token, "new_password": PASSWORD}
    assert (
        client.post("/api/v1/auth/password/reset", json=reset_body).status_code == 204
    )
    assert client.get(base.ME, headers=target).status_code == 401
    base.assert_envelope(
        client.post("/api/v1/auth/password/reset", json=reset_body),
        400,
        "invalid_request",
    )
    assert base.do_login(client, "target", PASSWORD).status_code == 200
    listed = client.get(USERS, headers=admin)
    for secret in (token, PASSWORD, "$argon2id$"):
        assert secret not in listed.text + capsys.readouterr().out


@pytest.mark.parametrize(
    "body",
    [
        {"expires_in_seconds": 59},
        {"expires_in_seconds": 86401},
        {"expires_in_seconds": True},
        {"expires_in_seconds": "900"},
        {"extra": 1},
    ],
)
def test_reset_lifetime_is_strict(db_url, client, admin, body):
    user_id = base.add_user(db_url, "target")
    base.assert_envelope(
        client.post(f"{USERS}/{user_id}/reset-link", headers=admin, json=body),
        400,
        "invalid_request",
    )


def test_unknown_user_and_missing_public_origin(db_url, client, admin, app):
    base.assert_envelope(
        client.patch(USERS + "/999999", headers=admin, json={"is_active": False}),
        404,
        "not_found",
    )
    base.assert_envelope(
        client.post(USERS + "/999999/reset-link", headers=admin, json={}),
        404,
        "not_found",
    )
    user_id = base.add_user(db_url, "target")
    app.state.settings = app.state.settings.model_copy(update={"public_origin": None})
    base.assert_envelope(
        client.post(f"{USERS}/{user_id}/reset-link", headers=admin, json={}),
        503,
        "service_unavailable",
    )


def test_duplicate_json_rejected_before_create(db_url, client, admin):
    raw = json.dumps(
        {
            "login": "one",
            "display_name": "One",
            "role": "viewer",
            "temporary_password": PASSWORD,
        }
    )
    raw = raw[:-1] + ', "role": "admin"}'
    base.assert_envelope(
        client.post(
            USERS, headers={**admin, "Content-Type": "application/json"}, content=raw
        ),
        400,
        "invalid_request",
    )
    assert base.fetch(db_url, "SELECT count(*) FROM app_user")[0][0] == 1


@pytest.mark.parametrize(
    "role, password", [("admin", "Ω" * 15), ("author", "x" * 1024)]
)
def test_create_accepts_contract_boundaries(client, admin, role, password):
    response = create(
        client,
        admin,
        login="x" * 128,
        display_name="N" * 256,
        role=role,
        temporary_password=password,
    )
    assert response.status_code == 201
    assert response.json()["role"] == role
    assert base.do_login(client, "X" * 128, password).status_code == 200


@pytest.mark.parametrize("lifetime", [60, 86400])
def test_reset_link_accepts_lifetime_boundaries(
    db_url, client, admin, app, clock, lifetime
):
    app.state.settings = app.state.settings.model_copy(
        update={"public_origin": "https://testserver"}
    )
    user_id = base.add_user(db_url, "target")
    response = client.post(
        f"{USERS}/{user_id}/reset-link",
        headers=admin,
        json={"expires_in_seconds": lifetime},
    )
    assert response.status_code == 201
    assert response.json()["expires_at"] == rfc3339(
        (clock() + timedelta(seconds=lifetime)).replace(microsecond=0)
    )

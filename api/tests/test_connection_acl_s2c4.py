"""S2c4 connection ACL HTTP and reusable admission guard contracts."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

import psycopg
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb

from sqlplus import connection_acl
from sqlplus.app import UTF8JSONResponse, access_denied, create_app
from sqlplus.passwords import Passwords
from sqlplus.sessions import Principal, require_guard, require_role

BASE_URL = "https://testserver"
PASSWORD = "s2c4-password"


class ManualClock:
    """A test clock that starts at UTC now and only moves forward."""

    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        assert delta >= timedelta(0)
        self.now += delta


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


@pytest.fixture
def app(db_url: str) -> FastAPI:
    application = create_app()
    application.state.passwords = Passwords()
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as value:
        yield value


def _connection_id_from_path(request: Request) -> int:
    return int(request.path_params["connection_id"])


async def _connection_use_route() -> UTF8JSONResponse:
    return UTF8JSONResponse({"ok": True})


async def _double_guard_connection_use_route(
    principal: Annotated[Principal, Depends(require_role("author", "admin"))],
) -> UTF8JSONResponse:
    del principal
    return UTF8JSONResponse({"ok": True})


async def _recording_resource_stage(request: Request, principal: Principal) -> None:
    del principal
    request.app.state.s2c4_stage_log.append("resource")
    if request.app.state.s2c4_resource_refuses:
        raise access_denied()


@pytest.fixture
def dependency_client(db_url: str, clock: ManualClock) -> Iterator[TestClient]:
    """A fresh app proves the factory without adding a production route."""
    application = create_app()
    application.state.clock = clock
    application.state.passwords = Passwords()
    application.state.s2c4_stage_log = []
    application.state.s2c4_resource_refuses = False
    application.add_api_route(
        "/_s2c4/connections/{connection_id:sqlplus_bigint}",
        _connection_use_route,
        methods=["GET"],
        dependencies=[
            Depends(
                connection_acl.require_connection_use(
                    _connection_id_from_path, "author", "admin"
                )
            ),
        ],
    )
    application.add_api_route(
        "/_s2c4/resources/{connection_id:sqlplus_bigint}",
        _connection_use_route,
        methods=["GET"],
        dependencies=[
            Depends(
                connection_acl.require_connection_use(
                    _connection_id_from_path,
                    "author",
                    "admin",
                    resource_stages=(_recording_resource_stage,),
                )
            )
        ],
    )
    application.add_api_route(
        "/_s2c4/post/connections/{connection_id:sqlplus_bigint}",
        _connection_use_route,
        methods=["POST"],
        dependencies=[
            Depends(
                connection_acl.require_connection_use(
                    _connection_id_from_path, "author", "admin"
                )
            )
        ],
    )
    application.add_api_route(
        "/_s2c4/double-guard/{connection_id:sqlplus_bigint}",
        _double_guard_connection_use_route,
        methods=["GET"],
        dependencies=[
            Depends(
                connection_acl.require_connection_use(
                    _connection_id_from_path, "author", "admin"
                )
            )
        ],
    )
    with TestClient(
        application, base_url=BASE_URL, raise_server_exceptions=False
    ) as value:
        yield value


def _add_user(url: str, login: str, role: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _add_connection(url: str, name: str, *, active: bool = True) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username, secret_provider, "
            "secret_payload, is_active) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "RETURNING id",
            (
                name,
                "db.example.test",
                "target",
                "target_user",
                "env",
                Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S2C4"}),
                active,
            ),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _replace_acl(
    url: str, connection_id: int, entries: list[tuple[str | None, int | None, bool]]
) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "DELETE FROM connection_acl WHERE connection_id = %s", (connection_id,)
        )
        for role, user_id, can_use in entries:
            conn.execute(
                "INSERT INTO connection_acl (connection_id, role, user_id, can_use) "
                "VALUES (%s, %s, %s, %s)",
                (connection_id, role, user_id, can_use),
            )


def _login(client: TestClient, login: str) -> str:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["csrf_token"])


def _entries(*items: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    return {"entries": list(items)}


def _denied(response) -> dict[str, object]:
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error_class"] == "denied"
    body.pop("trace_id")
    return body


def _assert_no_target(client: TestClient, attempts: int) -> None:
    registry = client.app.state.target_pools
    assert registry.connect_counter.attempts == attempts
    assert registry._entries == {}


def _session_idle_times(url: str, user_id: int) -> tuple[datetime, datetime, datetime]:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT last_seen_at, idle_expires_at, expires_at FROM session "
            "WHERE user_id = %s ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    assert row is not None
    return row


def test_connection_acl_crud_orders_replaces_and_applies_admin_guards(
    db_url: str, client: TestClient
) -> None:
    admin_id = _add_user(db_url, "s2c4-admin", "admin")
    author_id = _add_user(db_url, "s2c4-author", "author")
    viewer_id = _add_user(db_url, "s2c4-viewer", "viewer")
    connection_id = _add_connection(db_url, "s2c4-crud")
    csrf = _login(client, "s2c4-admin")
    headers = {"X-CSRF-Token": csrf}

    request_body = _entries(
        {"role": None, "user_id": str(viewer_id), "can_use": True},
        {"role": "viewer", "user_id": None, "can_use": False},
        {"role": "admin", "user_id": None, "can_use": False},
        {"role": None, "user_id": str(author_id), "can_use": True},
        {"role": "author", "user_id": None, "can_use": True},
    )
    put = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        json=request_body,
        headers=headers,
    )
    assert put.status_code == 200, put.text
    expected = {
        "connection_id": str(connection_id),
        "entries": [
            {"role": "admin", "user_id": None, "can_use": False},
            {"role": "author", "user_id": None, "can_use": True},
            {"role": "viewer", "user_id": None, "can_use": False},
            {"role": None, "user_id": str(author_id), "can_use": True},
            {"role": None, "user_id": str(viewer_id), "can_use": True},
        ],
    }
    assert put.json() == expected
    got = client.get(f"/api/v1/admin/connections/{connection_id}/acl")
    assert got.status_code == 200, got.text
    assert got.json() == expected

    replacement = _entries({"role": None, "user_id": str(admin_id), "can_use": True})
    replaced = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        json=replacement,
        headers=headers,
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json() == {
        "connection_id": str(connection_id),
        "entries": [{"role": None, "user_id": str(admin_id), "can_use": True}],
    }
    emptied = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        json=_entries(),
        headers=headers,
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json() == {"connection_id": str(connection_id), "entries": []}

    for login in ("s2c4-author", "s2c4-viewer"):
        user_csrf = _login(client, login)
        assert _denied(client.get(f"/api/v1/admin/connections/{connection_id}/acl"))[
            "details"
        ] == {"message_key": "auth.denied"}
        assert _denied(
            client.put(
                f"/api/v1/admin/connections/{connection_id}/acl",
                json=replacement,
                headers={"X-CSRF-Token": user_csrf},
            )
        )["details"] == {"message_key": "auth.denied"}

    headers = {"X-CSRF-Token": _login(client, "s2c4-admin")}
    csrf_missing = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl", json=replacement
    )
    assert csrf_missing.status_code == 403
    assert csrf_missing.json()["error_class"] == "csrf"
    for method in ("get", "put"):
        response = getattr(client, method)(
            "/api/v1/admin/connections/999999/acl",
            **({"json": replacement, "headers": headers} if method == "put" else {}),
        )
        assert response.status_code == 404, response.text


def test_connection_acl_invalid_requests_leave_acl_unchanged(
    db_url: str, client: TestClient
) -> None:
    author_id = _add_user(db_url, "s2c4-invalid-admin", "admin")
    connection_id = _add_connection(db_url, "s2c4-invalid")
    csrf = _login(client, "s2c4-invalid-admin")
    headers = {"X-CSRF-Token": csrf}
    valid = _entries({"role": "author", "user_id": None, "can_use": True})
    assert (
        client.put(
            f"/api/v1/admin/connections/{connection_id}/acl",
            json=valid,
            headers=headers,
        ).status_code
        == 200
    )
    unchanged = client.get(f"/api/v1/admin/connections/{connection_id}/acl").json()
    invalid_bodies = (
        _entries(
            {"role": "author", "user_id": None, "can_use": True},
            {"role": "author", "user_id": None, "can_use": False},
        ),
        _entries({"role": None, "user_id": "999999", "can_use": True}),
        _entries({"role": "author", "user_id": str(author_id), "can_use": True}),
        _entries({"role": None, "user_id": None, "can_use": True}),
        _entries({"role": "operator", "user_id": None, "can_use": True}),
        _entries(
            {
                "role": "author",
                "user_id": None,
                "can_use": True,
                "unexpected": True,
            }
        ),
        _entries({"role": None, "user_id": 5, "can_use": True}),
        _entries({"role": None, "user_id": "01", "can_use": True}),
        _entries({"role": None, "user_id": "+1", "can_use": True}),
        _entries({"role": None, "user_id": " 1", "can_use": True}),
        _entries({"role": None, "user_id": "0", "can_use": True}),
        _entries(
            {
                "role": None,
                "user_id": "9223372036854775808",
                "can_use": True,
            }
        ),
    )
    for body in invalid_bodies:
        rejected = client.put(
            f"/api/v1/admin/connections/{connection_id}/acl",
            json=body,
            headers=headers,
        )
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["error_class"] == "invalid_request"
        current = client.get(f"/api/v1/admin/connections/{connection_id}/acl")
        assert current.status_code == 200
        assert current.json() == unchanged

    malformed = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        content=b"{not json",
        headers={**headers, "Content-Type": "application/json"},
    )
    assert malformed.status_code == 400, malformed.text
    assert malformed.json()["error_class"] == "invalid_request"
    assert (
        client.get(f"/api/v1/admin/connections/{connection_id}/acl").json() == unchanged
    )


def test_connection_acl_put_checks_csrf_before_role_and_allows_inactive_management(
    db_url: str, client: TestClient
) -> None:
    _add_user(db_url, "s2c4-inactive-admin", "admin")
    _add_user(db_url, "s2c4-csrf-author", "author")
    _add_user(db_url, "s2c4-csrf-viewer", "viewer")
    connection_id = _add_connection(db_url, "s2c4-inactive-management", active=False)
    replacement = _entries({"role": "author", "user_id": None, "can_use": True})
    admin_csrf = _login(client, "s2c4-inactive-admin")
    headers = {"X-CSRF-Token": admin_csrf}

    put = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        json=replacement,
        headers=headers,
    )
    assert put.status_code == 200, put.text
    assert (
        client.get(f"/api/v1/admin/connections/{connection_id}/acl").json()
        == put.json()
    )

    for login in ("s2c4-csrf-author", "s2c4-csrf-viewer"):
        _login(client, login)
        rejected = client.put(
            f"/api/v1/admin/connections/{connection_id}/acl", json=_entries()
        )
        assert rejected.status_code == 403, rejected.text
        assert rejected.json()["error_class"] == "csrf"

    _login(client, "s2c4-inactive-admin")
    current = client.get(f"/api/v1/admin/connections/{connection_id}/acl")
    assert current.status_code == 200, current.text
    assert current.json() == put.json()
    emptied = client.put(
        f"/api/v1/admin/connections/{connection_id}/acl",
        json=_entries(),
        headers={"X-CSRF-Token": _login(client, "s2c4-inactive-admin")},
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json() == {"connection_id": str(connection_id), "entries": []}


def test_connection_acl_dependency_allows_each_effective_principal(
    db_url: str, dependency_client: TestClient
) -> None:
    author_id = _add_user(db_url, "s2c4-effective-author", "author")
    connection_id = _add_connection(db_url, "s2c4-effective")
    _login(dependency_client, "s2c4-effective-author")
    route = f"/_s2c4/connections/{connection_id}"
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts

    _replace_acl(db_url, connection_id, [(None, author_id, True)])
    assert dependency_client.get(route).status_code == 200
    _replace_acl(db_url, connection_id, [("author", None, True)])
    assert dependency_client.get(route).status_code == 200

    _replace_acl(
        db_url, connection_id, [("author", None, True), (None, author_id, True)]
    )
    assert dependency_client.get(route).status_code == 200
    _replace_acl(
        db_url, connection_id, [("author", None, True), (None, author_id, False)]
    )
    assert dependency_client.get(route).status_code == 200
    _replace_acl(
        db_url, connection_id, [("author", None, False), (None, author_id, True)]
    )
    assert dependency_client.get(route).status_code == 200
    _assert_no_target(dependency_client, attempts)


def test_connection_acl_dependency_no_oracle_and_false_entries_do_not_grant(
    db_url: str, dependency_client: TestClient
) -> None:
    author_id = _add_user(db_url, "s2c4-denied-author", "author")
    no_entry_id = _add_connection(db_url, "s2c4-no-entry")
    false_entry_id = _add_connection(db_url, "s2c4-false-entry")
    inactive_id = _add_connection(db_url, "s2c4-inactive", active=False)
    _replace_acl(db_url, false_entry_id, [(None, author_id, False)])
    _replace_acl(db_url, inactive_id, [(None, author_id, True)])
    _login(dependency_client, "s2c4-denied-author")
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts

    denied = [
        _denied(dependency_client.get(f"/_s2c4/connections/{connection_id}"))
        for connection_id in (no_entry_id, false_entry_id, inactive_id, 999999)
    ]
    assert denied[0] == denied[1] == denied[2] == denied[3]
    _assert_no_target(dependency_client, attempts)


def test_connection_acl_dependency_enforces_zone_and_admin_has_no_bypass(
    db_url: str, dependency_client: TestClient
) -> None:
    author_id = _add_user(db_url, "s2c4-zone-author", "author")
    _add_user(db_url, "s2c4-zone-admin", "admin")
    connection_a = _add_connection(db_url, "s2c4-zone-a")
    connection_b = _add_connection(db_url, "s2c4-zone-b")
    _replace_acl(db_url, connection_a, [(None, author_id, True)])
    _login(dependency_client, "s2c4-zone-author")
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts
    assert (
        dependency_client.get(f"/_s2c4/connections/{connection_a}").status_code == 200
    )
    denied_b = _denied(dependency_client.get(f"/_s2c4/connections/{connection_b}"))
    _assert_no_target(dependency_client, attempts)

    _login(dependency_client, "s2c4-zone-admin")
    denied_admin = _denied(dependency_client.get(f"/_s2c4/connections/{connection_b}"))
    assert denied_admin == denied_b


def test_connection_acl_dependency_role_gate_precedes_acl(
    db_url: str, dependency_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer_id = _add_user(db_url, "s2c4-order-viewer", "viewer")
    connection_id = _add_connection(db_url, "s2c4-order")
    _replace_acl(db_url, connection_id, [(None, viewer_id, True)])
    calls: list[tuple[Any, ...]] = []

    async def can_use_spy(*args: Any) -> bool:
        calls.append(args)
        return True

    monkeypatch.setattr(connection_acl, "can_use", can_use_spy)
    _login(dependency_client, "s2c4-order-viewer")
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts
    response = dependency_client.get(f"/_s2c4/connections/{connection_id}")
    assert _denied(response)["details"] == {"message_key": "auth.denied"}
    assert calls == []
    _assert_no_target(dependency_client, attempts)


def test_connection_acl_dependency_composes_resource_before_can_use(
    db_url: str,
    dependency_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_user(db_url, "s2c4-resource-author", "author")
    connection_id = _add_connection(db_url, "s2c4-resource")
    calls: list[str] = []

    async def can_use_spy(*args: Any) -> bool:
        del args
        calls.append("can_use")
        return True

    monkeypatch.setattr(connection_acl, "can_use", can_use_spy)
    _login(dependency_client, "s2c4-resource-author")
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts
    route = f"/_s2c4/resources/{connection_id}"

    dependency_client.app.state.s2c4_resource_refuses = True
    rejected = dependency_client.get(route)
    assert _denied(rejected)["details"] == {"message_key": "auth.denied"}
    assert dependency_client.app.state.s2c4_stage_log == ["resource"]
    assert calls == []

    dependency_client.app.state.s2c4_resource_refuses = False
    dependency_client.app.state.s2c4_stage_log.clear()
    accepted = dependency_client.get(route)
    assert accepted.status_code == 200, accepted.text
    assert dependency_client.app.state.s2c4_stage_log == ["resource"]
    assert calls == ["can_use"]
    _assert_no_target(dependency_client, attempts)


def test_connection_acl_dependency_rejects_double_guard(
    db_url: str, dependency_client: TestClient
) -> None:
    author_id = _add_user(db_url, "s2c4-double-guard-author", "author")
    connection_id = _add_connection(db_url, "s2c4-double-guard")
    _replace_acl(db_url, connection_id, [(None, author_id, True)])
    _login(dependency_client, "s2c4-double-guard-author")
    attempts = dependency_client.app.state.target_pools.connect_counter.attempts
    response = dependency_client.get(f"/_s2c4/double-guard/{connection_id}")
    assert response.status_code == 500, response.text
    assert response.json()["error_class"] == "internal"
    _assert_no_target(dependency_client, attempts)


def test_connection_acl_dependency_rejections_do_not_refresh_idle_window(
    db_url: str, dependency_client: TestClient, clock: ManualClock
) -> None:
    author_id = _add_user(db_url, "s2c4-idle-author", "author")
    viewer_id = _add_user(db_url, "s2c4-idle-viewer", "viewer")
    allowed_id = _add_connection(db_url, "s2c4-idle-allowed")
    no_entry_id = _add_connection(db_url, "s2c4-idle-no-entry")
    false_entry_id = _add_connection(db_url, "s2c4-idle-false-entry")
    inactive_id = _add_connection(db_url, "s2c4-idle-inactive", active=False)
    _replace_acl(db_url, allowed_id, [(None, author_id, True)])
    _replace_acl(db_url, false_entry_id, [(None, author_id, False)])
    _replace_acl(db_url, inactive_id, [(None, author_id, True)])

    _login(dependency_client, "s2c4-idle-author")
    author_before = _session_idle_times(db_url, author_id)
    clock.advance(timedelta(minutes=10))
    for connection_id in (999999, inactive_id, no_entry_id, false_entry_id):
        assert _denied(dependency_client.get(f"/_s2c4/connections/{connection_id}"))[
            "details"
        ] == {"message_key": "auth.denied"}
        assert _session_idle_times(db_url, author_id)[:2] == author_before[:2]

    dependency_client.app.state.s2c4_resource_refuses = True
    assert _denied(dependency_client.get(f"/_s2c4/resources/{allowed_id}"))[
        "details"
    ] == {"message_key": "auth.denied"}
    assert _session_idle_times(db_url, author_id)[:2] == author_before[:2]
    dependency_client.app.state.s2c4_resource_refuses = False

    csrf_rejected = dependency_client.post(f"/_s2c4/post/connections/{allowed_id}")
    assert csrf_rejected.status_code == 403, csrf_rejected.text
    assert csrf_rejected.json()["error_class"] == "csrf"
    assert _session_idle_times(db_url, author_id)[:2] == author_before[:2]

    accepted = dependency_client.get(f"/_s2c4/connections/{allowed_id}")
    assert accepted.status_code == 200, accepted.text
    author_after = _session_idle_times(db_url, author_id)
    assert author_after[0] == clock.now
    assert author_after[1] == min(author_before[2], clock.now + timedelta(minutes=30))

    _replace_acl(db_url, allowed_id, [(None, viewer_id, True)])
    _login(dependency_client, "s2c4-idle-viewer")
    viewer_before = _session_idle_times(db_url, viewer_id)
    # Without a clock step a refresh would rewrite the same timestamps.
    clock.advance(timedelta(minutes=1))
    assert _denied(dependency_client.get(f"/_s2c4/connections/{allowed_id}"))[
        "details"
    ] == {"message_key": "auth.denied"}
    assert _session_idle_times(db_url, viewer_id)[:2] == viewer_before[:2]


def test_require_guard_requires_at_least_one_role() -> None:
    with pytest.raises(ValueError):
        require_guard()

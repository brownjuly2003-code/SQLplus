"""LOC1: Unicode contracts on real PostgreSQL, including a libc C control."""

from __future__ import annotations

import io
import secrets
import sys

import psycopg
import pytest
import test_auth_session as base
from fastapi.testclient import TestClient
from pgutil import NAME_RE, _drop_database, database_url, require_postgres

from sqlplus.cli import main as cli_main

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

TITLES = ["операции", "Продажи по месяцам", "сводки", "Январь"]


def _connection(conn: psycopg.Connection, name: str) -> int:
    row = conn.execute(
        "INSERT INTO connection (name, host, port, dbname, username, "
        "secret_provider, secret_payload) VALUES (%s, 'localhost', 5432, "
        "'unused', 'unused', 'env', '{\"env_var\":\"SQLPLUS_TARGET_PASSWORD_LOC1_UNUSED\"}') RETURNING id",
        (name,),
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def catalog(db_url: str, client: TestClient) -> TestClient:
    user_id = base.add_user(db_url, role="admin")
    with psycopg.connect(db_url) as conn:
        connection_id = _connection(conn, "Каталог")
        for index, title in enumerate(TITLES):
            row = conn.execute(
                "INSERT INTO report (connection_id, slug, title, folder, owner_id) "
                "VALUES (%s, %s, %s, 'LOC1', %s) RETURNING id",
                (connection_id, f"loc1_{index}", title, user_id),
            ).fetchone()
            assert row is not None
            conn.execute(
                "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
                (row[0], user_id),
            )
            conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_edit) "
                "VALUES (%s, %s, true)",
                (row[0], user_id),
            )
    response = base.do_login(client)
    assert response.status_code == 200, response.text
    client.cookies.set("__Host-sqlplus_session", base.issued_cookie(response))
    return client


def test_database_has_explicit_icu_und_locale(db_url: str) -> None:
    with psycopg.connect(db_url) as conn:
        # PostgreSQL 17 renamed daticulocale to datlocale.
        column = "datlocale" if conn.info.server_version >= 170000 else "daticulocale"
        assert conn.execute(
            f"SELECT datlocprovider, datcollate, datctype, {column} "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone() == ("i", "C", "C", "und")
        assert conn.execute("SELECT lower('П') = 'п'").fetchone() == (True,)


@pytest.mark.parametrize("search", ["продажи", "ПРОДАЖИ"])
def test_catalog_search_folds_cyrillic(catalog: TestClient, search: str) -> None:
    response = catalog.get("/api/v1/reports", params={"search": search})
    assert response.status_code == 200, response.text
    assert [item["title"] for item in response.json()["items"]] == [TITLES[1]]
    assert catalog.app.state.target_pools.connect_counter.attempts == 0


def test_catalog_unicode_order_and_cursor(catalog: TestClient) -> None:
    titles = []
    params = {"limit": "1"}
    for _ in TITLES:
        response = catalog.get("/api/v1/reports", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        titles.extend(item["title"] for item in page["items"])
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]
    assert titles == TITLES
    assert page["next_cursor"] is None


def test_cyrillic_login_signs_in_in_another_case(
    db_url: str, client: TestClient
) -> None:
    base.add_user(db_url, "Пользователь", password=base.PASSWORD)
    for login in ("пользователь", "ПОЛЬЗОВАТЕЛЬ"):
        response = base.do_login(client, login=login, password=base.PASSWORD)
        assert response.status_code == 200, response.text
        assert base.issued_cookie(response)


def test_cyrillic_login_duplicate_is_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base.add_user(db_url, "Пользователь", role="admin")
    monkeypatch.setattr(
        sys, "stdin", io.TextIOWrapper(io.BytesIO(b"loc1-password-sentinel\n"))
    )
    result = cli_main(
        [
            "admin",
            "create",
            "--login",
            "пользователь",
            "--display-name",
            "LOC1",
            "--password-stdin",
        ]
    )
    assert result != 0
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "sqlplus: admin create: the login already exists\n"
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT count(*) FROM app_user").fetchone() == (1,)
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "SELECT 'пользователь', display_name, role, password_hash FROM app_user"
            )


def test_cyrillic_connection_duplicate_returns_api_conflict(
    db_url: str, client: TestClient
) -> None:
    base.add_user(db_url, role="admin")
    with psycopg.connect(db_url) as conn:
        _connection(conn, "Продажи")
        other_id = _connection(conn, "Другое")
    login = base.do_login(client)
    assert login.status_code == 200, login.text
    client.cookies.set("__Host-sqlplus_session", base.issued_cookie(login))
    response = client.patch(
        f"/api/v1/admin/connections/{other_id}",
        headers={"X-CSRF-Token": login.json()["csrf_token"]},
        json={"name": "продажи"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error_class"] == "conflict"
    assert response.json()["details"]["message_key"] == "resource.conflict"
    assert client.app.state.target_pools.connect_counter.attempts == 0
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT name FROM connection ORDER BY id").fetchall() == [
            ("Продажи",),
            ("Другое",),
        ]
        with pytest.raises(psycopg.errors.UniqueViolation):
            _connection(conn, "продажи")


def test_old_libc_c_database_exposes_case_folding_and_order_defect() -> None:
    admin_url = require_postgres()
    name = "sqlplus_test_" + secrets.token_hex(8)
    assert NAME_RE.fullmatch(name)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(
            f"CREATE DATABASE \"{name}\" LOCALE_PROVIDER libc LOCALE 'C' "
            "TEMPLATE template0 ENCODING 'UTF8'"
        )
        try:
            with psycopg.connect(database_url(admin_url, name)) as conn:
                assert conn.execute("SELECT lower('П') = 'п'").fetchone() == (False,)
                assert conn.execute(
                    "SELECT lower('ПОЛЬЗОВАТЕЛЬ') = lower('пользователь')"
                ).fetchone() == (False,)
                for search in ("продажи", "ПРОДАЖИ"):
                    found = conn.execute(
                        "SELECT strpos(lower(%s), lower(%s)) > 0",
                        (TITLES[1], search),
                    ).fetchone()
                    assert found == (False,)
                ordered = conn.execute(
                    "SELECT v FROM unnest(%s::text[]) AS t(v) ORDER BY lower(v)",
                    (TITLES,),
                ).fetchall()
                assert [row[0] for row in ordered] != TITLES
                conn.execute("CREATE TEMP TABLE names (name text NOT NULL)")
                conn.execute("CREATE UNIQUE INDEX names_ci ON names (lower(name))")
                conn.execute("INSERT INTO names VALUES ('Продажи'), ('продажи')")
                assert conn.execute("SELECT count(*) FROM names").fetchone() == (2,)
        finally:
            _drop_database(admin, name)

"""Serve a real API against a disposable, guarded PostgreSQL database."""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api" / "tests"))
from pgutil import (
    NAME_RE,
    _drop_database,
    require_postgres,
    throwaway_database,
    upgrade_head,
)
from sqlplus.cli import run_serve
from sqlplus.passwords import Passwords

STATE = ROOT / ".tmp" / "frontend-e2e.json"
PASSWORD = "SQLplus-browser-fixture-2026"


def seed(url: str) -> None:
    passwords = Passwords()
    with psycopg.connect(url) as conn:
        users = {}
        for role, name in (("viewer", "Анна Смирнова"), ("author", "Олег Волков")):
            row = conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (f"acc_{role}", name, role, passwords.hash(PASSWORD)),
            ).fetchone()
            assert row is not None
            users[role] = row[0]
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username, secret_provider, "
            "secret_payload) VALUES ('fixture', 'unreachable.invalid', 'fixture', "
            "'fixture', 'env', %s) RETURNING id",
            (Jsonb({"env_var": "SQLPLUS_E2E_UNUSED_TARGET"}),),
        ).fetchone()
        assert row is not None
        for slug, title, published in (
            ("sales_by_month_category", "Продажи по месяцам и категориям", True),
            ("private_draft", "Закрытый черновик", False),
        ):
            report = conn.execute(
                "INSERT INTO report (connection_id, slug, title, folder, owner_id) "
                "VALUES (%s, %s, %s, 'Продажи', %s) RETURNING id",
                (row[0], slug, title, users["author"]),
            ).fetchone()
            assert report is not None
            conn.execute(
                "INSERT INTO report_draft (report_id, updated_by) VALUES (%s, %s)",
                (report[0], users["author"]),
            )
            conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_view) VALUES (%s, %s, true)",
                (report[0], users["viewer"]),
            )
            conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_view, can_edit) "
                "VALUES (%s, %s, true, true)",
                (report[0], users["author"]),
            )
            if published:
                revision = conn.execute(
                    "INSERT INTO report_revision (report_id, revision_no, "
                    "seal_idempotency_key, source_draft_version, sql_text, sql_hash, "
                    "bind_sql, visualization, sort_contract, budget, export_budget, "
                    "export_allowed, param_contract_hash, schema_fingerprint, sealed_by) "
                    "VALUES (%s, 1, 'fixture-seal', 1, 'SELECT 1 AS id', %s, "
                    "'SELECT 1 AS id', 'table', %s, '{}', '{}', false, %s, %s, %s) "
                    "RETURNING id",
                    (
                        report[0],
                        "b" * 64,
                        Jsonb(
                            [
                                {
                                    "column": "id",
                                    "direction": "asc",
                                    "nulls": "last",
                                    "tie_breaker": True,
                                }
                            ]
                        ),
                        "c" * 64,
                        "a" * 64,
                        users["author"],
                    ),
                ).fetchone()
                assert revision is not None
                conn.execute(
                    "UPDATE report SET published_revision_id = %s WHERE id = %s",
                    (revision[0], report[0]),
                )


if "--cleanup" in sys.argv:
    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if not NAME_RE.fullmatch(state["name"]):
            raise RuntimeError("refusing cleanup outside sqlplus_test_* guard")
        with psycopg.connect(state["admin_url"], autocommit=True) as conn:
            _drop_database(conn, state["name"])
        STATE.unlink()
else:
    admin_url = require_postgres()
    with throwaway_database(admin_url) as url:
        os.environ["SQLPLUS_DATABASE_URL"] = url
        os.environ["SQLPLUS_SECRET_KEY"] = (
            base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        )
        upgrade_head()
        seed(url)
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(
            json.dumps(
                {"name": conninfo_to_dict(url)["dbname"], "admin_url": admin_url}
            ),
            encoding="utf-8",
            newline="\n",
        )
        run_serve(host="127.0.0.1", port=8765)

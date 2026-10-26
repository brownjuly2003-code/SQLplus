"""Serve a real API against a disposable, guarded PostgreSQL database."""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api" / "tests"))
from pgutil import (  # noqa: E402
    NAME_RE,
    _drop_database,
    require_postgres,
    throwaway_database,
    upgrade_head,
)
from report_fixture import seed_reports  # noqa: E402
from sqlplus.cli import run_serve  # noqa: E402
from sqlplus.passwords import Passwords  # noqa: E402
from sqlplus.reset_tokens import issue, unix_micros  # noqa: E402

STATE = ROOT / ".tmp" / "frontend-e2e.json"
RESET_LINKS = ROOT / ".tmp" / "frontend-reset-links.json"
PASSWORD = "SQLplus-browser-fixture-2026"


def seed(url: str, master: bytes) -> None:
    passwords = Passwords()
    with psycopg.connect(url) as conn:
        users = {}
        for role, name in (
            ("viewer", "Анна Смирнова"),
            ("author", "Олег Волков"),
            ("admin", "Мария Белова"),
        ):
            row = conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (f"acc_{role}", name, role, passwords.hash(PASSWORD)),
            ).fetchone()
            assert row is not None
            users[role] = row[0]
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES ('acc_author_noedit', 'Автор без доступа', 'author', %s)",
            (passwords.hash(PASSWORD),),
        )
        links = {}
        for name in ("success", "active", "other", "expired", "empty"):
            row = conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "VALUES (%s, %s, 'viewer', %s) "
                "RETURNING id, password_changed_at, password_hash, reset_epoch",
                (f"acc_reset_{name}", f"Reset {name}", passwords.hash(PASSWORD)),
            ).fetchone()
            assert row is not None
            expiry = int(datetime.now(timezone.utc).timestamp())
            expiry += -60 if name == "expired" else 3600
            token = issue(
                master,
                row[0],
                expiry,
                unix_micros(row[1]),
                row[2],
                reset_epoch=row[3],
            )
            links[name] = f"/login#reset_token={token}"
        RESET_LINKS.parent.mkdir(parents=True, exist_ok=True)
        RESET_LINKS.write_text(json.dumps(links), encoding="utf-8", newline="\n")
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username, secret_provider, "
            "secret_payload) VALUES ('fixture', 'unreachable.invalid', 'fixture', "
            "'fixture', 'env', %s) RETURNING id",
            (Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_E2E_UNUSED"}),),
        ).fetchone()
        assert row is not None
        reports = [
            (
                "sales_by_month_category",
                "Продажи по месяцам и категориям",
                "Продажи",
                "published",
            ),
            ("private_draft", "Закрытый черновик", "Продажи", "draft"),
            ("retired_report", "Снятый отчёт", "Продажи", "retired"),
            ("orders", "Заказы в работе", "Операции", "published"),
            ("unfiled", "Обзор без папки", "", "published"),
            ("last_folder", "План на январь", "Январь", "published"),
        ]
        reports.extend(
            (f"summary_{number:03}", f"Сводка {number:03}", "Сводки", "published")
            for number in range(1, 102)
        )
        for slug, title, folder, status in reports:
            if slug == "sales_by_month_category":
                continue
            report = conn.execute(
                "INSERT INTO report (connection_id, slug, title, folder, owner_id, description) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (row[0], slug, title, folder, users["author"], f"Описание: {title}"),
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
            if status != "draft":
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
                if status == "published":
                    conn.execute(
                        "UPDATE report SET published_revision_id = %s WHERE id = %s",
                        (revision[0], report[0]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO publication_event (report_id, revision_id, action, "
                        "actor_id, idempotency_key) VALUES (%s, %s, 'retire', %s, 'fixture-retire')",
                        (report[0], revision[0], users["author"]),
                    )
                if slug == "orders":
                    conn.execute(
                        "INSERT INTO run (trace_id, user_id, revision_id, connection_id, "
                        "kind, params_hash, budget, status, started_at, deadline_at, finished_at, "
                        "error_class, sql_hash) VALUES (%s, %s, %s, %s, 'view', %s, '{}', "
                        "'failed', current_timestamp, current_timestamp + interval '1 minute', current_timestamp, "
                        "'schema_drift', %s)",
                        (
                            uuid4(),
                            users["viewer"],
                            revision[0],
                            row[0],
                            "d" * 64,
                            "b" * 64,
                        ),
                    )


if "--cleanup" in sys.argv:
    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
        names = [
            state["name"],
            *([state["target_name"]] if "target_name" in state else []),
        ]
        if not all(NAME_RE.fullmatch(name) for name in names):
            raise RuntimeError("refusing cleanup outside sqlplus_test_* guard")
        with psycopg.connect(state["admin_url"], autocommit=True) as conn:
            for name in names:
                _drop_database(conn, name)
        STATE.unlink()
        RESET_LINKS.unlink(missing_ok=True)
else:
    admin_url = require_postgres()
    with (
        throwaway_database(admin_url) as url,
        throwaway_database(admin_url) as target_url,
    ):
        os.environ["SQLPLUS_DATABASE_URL"] = url
        os.environ["SQLPLUS_PUBLIC_ORIGIN"] = os.environ.get(
            "SQLPLUS_WEB_URL", "http://localhost:4173"
        )
        master = secrets.token_bytes(32)
        os.environ["SQLPLUS_SECRET_KEY"] = (
            base64.urlsafe_b64encode(master).decode().rstrip("=")
        )
        upgrade_head()
        seed(url, master)
        seed_reports(url, target_url)
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(
            json.dumps(
                {
                    "name": conninfo_to_dict(url)["dbname"],
                    "target_name": conninfo_to_dict(target_url)["dbname"],
                    "admin_url": admin_url,
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        run_serve(host="127.0.0.1", port=8765)

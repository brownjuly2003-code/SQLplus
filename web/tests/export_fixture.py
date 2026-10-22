"""S9 browser acceptance identities and a connection to the existing x1M target."""

import json
import re
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict
from sqlplus.passwords import Passwords

state = json.loads(
    (Path(__file__).resolve().parents[2] / ".tmp/frontend-e2e.json").read_text(
        encoding="utf-8"
    )
)
if not re.fullmatch(r"sqlplus_test_[a-z0-9_]+", state["name"]):
    raise RuntimeError("refusing setup outside sqlplus_test_* guard")
connection = conninfo_to_dict(state["admin_url"])
connection["dbname"] = state["name"]
with psycopg.connect(**connection) as conn:
    users = {}
    for login in ("acc_exporter", "acc_pii"):
        row = conn.execute(
            "SELECT id FROM app_user WHERE login = %s", (login,)
        ).fetchone()
        if row is None:
            row = conn.execute(
                "INSERT INTO app_user (login, display_name, role, password_hash) "
                "VALUES (%s, %s, 'viewer', %s) RETURNING id",
                (login, login, Passwords().hash("SQLplus-browser-fixture-2026")),
            ).fetchone()
        users[login] = str(row[0])
    row = conn.execute(
        "SELECT id FROM connection WHERE name = 's9b_northwind_1m'"
    ).fetchone()
    if row is None:
        row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload) SELECT 's9b_northwind_1m', "
            "host, port, 'northwind_1m', username, secret_provider, secret_payload "
            "FROM connection WHERE name = 'northwind' RETURNING id"
        ).fetchone()
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, can_use) "
            "SELECT %s, id, true FROM app_user WHERE login = 'acc_author'",
            (row[0],),
        )
    print(json.dumps({"users": users, "connection_id": str(row[0])}))

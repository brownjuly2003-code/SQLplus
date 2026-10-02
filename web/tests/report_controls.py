"""Bounded controls for the guarded frontend acceptance databases."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api" / "tests"))
from pgutil import NAME_RE, database_url  # noqa: E402
from test_targets_s2c2 import _northwind_password  # noqa: E402

state = json.loads((ROOT / ".tmp" / "frontend-e2e.json").read_text(encoding="utf-8"))
if not all(NAME_RE.fullmatch(state[key]) for key in ("name", "target_name")):
    raise RuntimeError("refusing controls outside sqlplus_test_* guard")

action = sys.argv[1]
if action == "baseline":
    admin = conninfo_to_dict(state["admin_url"])
    with psycopg.connect(
        host=admin.get("host", "localhost"),
        port=admin.get("port", "5432"),
        dbname="northwind_100k",
        user="northwind_ro",
        password=_northwind_password(),
        options="-c default_transaction_read_only=on",
    ) as conn:
        rows = conn.execute("SELECT count(*) FROM order_details").fetchone()[0]
        version = conn.execute("SHOW server_version").fetchone()[0]
        primary_key = conn.execute(
            "SELECT pg_get_indexdef(indexrelid) FROM pg_index "
            "WHERE indrelid = 'order_details'::regclass AND indisprimary"
        ).fetchone()[0]
        read_only = conn.execute("SHOW transaction_read_only").fetchone()[0]
    print(
        json.dumps(
            {
                "database": "northwind_100k",
                "role": "northwind_ro",
                "rows": rows,
                "postgres_version": version,
                "primary_key": primary_key,
                "read_only": read_only,
                "python_version": sys.version.split()[0],
            }
        )
    )
elif action == "idle":
    with psycopg.connect(database_url(state["admin_url"], state["name"])) as conn:
        count = conn.execute(
            "SELECT count(*) FROM run WHERE status = 'running'"
        ).fetchone()[0]
    if count:
        raise RuntimeError(f"fixture still has {count} running or queued runs")
    print(json.dumps({"active_runs": count}))
elif action == "observe-slot":
    with psycopg.connect(
        database_url(state["admin_url"], state["target_name"]), autocommit=True
    ) as conn:
        print(json.dumps({"ready": True}), flush=True)
        deadline = time.monotonic() + 5
        while True:
            row = conn.execute(
                "SELECT extract(epoch FROM (clock_timestamp() - query_start)) * 1000 "
                "FROM pg_stat_activity WHERE datname = %s "
                "AND application_name = 'sqlplus' AND state = 'active' "
                "AND wait_event = 'PgSleep'",
                (state["target_name"],),
            ).fetchone()
            if row:
                print(
                    json.dumps(
                        {
                            "sleep_elapsed_ms": float(row[0]),
                            "observed_at": time.time() * 1000,
                        }
                    ),
                    flush=True,
                )
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("fixture target slot was not occupied")
            time.sleep(0.02)
elif action in {"drift", "restore", "wait-for-slot"}:
    with psycopg.connect(
        database_url(state["admin_url"], state["target_name"]), autocommit=True
    ) as conn:
        if action == "drift":
            conn.execute(
                "ALTER TABLE s6b_drift ALTER COLUMN value TYPE integer USING value::integer"
            )
        elif action == "restore":
            conn.execute(
                "ALTER TABLE s6b_drift ALTER COLUMN value TYPE text USING value::text"
            )
        else:
            deadline = time.monotonic() + 5
            while not conn.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = %s "
                "AND application_name = 'sqlplus' AND state = 'active' "
                "AND wait_event = 'PgSleep')",
                (state["target_name"],),
            ).fetchone()[0]:
                if time.monotonic() >= deadline:
                    raise RuntimeError("fixture target slot was not occupied")
                time.sleep(0.02)
    print(json.dumps({"action": action}))
else:
    raise RuntimeError("unknown fixture control")

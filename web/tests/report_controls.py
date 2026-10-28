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
if action in {"baseline", "baseline-1m"}:
    # M-FIRST carriers (ACCEPTANCE §7.6): REF-3 on ×100k, or on ×1M for S13.
    database = "northwind_1m" if action == "baseline-1m" else "northwind_100k"
    admin = conninfo_to_dict(state["admin_url"])
    with psycopg.connect(
        host=admin.get("host", "localhost"),
        port=admin.get("port", "5432"),
        dbname=database,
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
                "database": database,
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
elif action == "reap":
    # S10 journal: an expired running view of `orders` by acc_viewer, aborted
    # by the real reaper, as a deadline passed under a stopped worker.
    from uuid import uuid4

    from sqlplus.execution.runs import reap_runs

    with psycopg.connect(database_url(state["admin_url"], state["name"])) as conn:
        row = conn.execute(
            "SELECT app_user.id, report.published_revision_id, report.connection_id "
            "FROM report JOIN app_user ON app_user.login = 'acc_viewer' "
            "WHERE report.slug = 'orders'"
        ).fetchone()
        trace = uuid4()
        conn.execute(
            "INSERT INTO run (trace_id, user_id, revision_id, connection_id, kind, "
            "params_hash, budget, status, started_at, deadline_at, sql_hash) "
            "VALUES (%s, %s, %s, %s, 'view', %s, '{}', 'running', "
            "clock_timestamp() - interval '2 minutes', "
            "clock_timestamp() - interval '1 minute', %s)",
            (trace, *row, "e" * 64, "b" * 64),
        )
        conn.commit()
        if trace not in reap_runs(conn):
            raise RuntimeError("the reaper did not abort the expired run")
    print(json.dumps({"trace_id": str(trace)}))
elif action == "retention":
    from uuid import uuid4

    with psycopg.connect(database_url(state["admin_url"], state["name"])) as conn:
        owner = conn.execute(
            "SELECT id FROM app_user WHERE login='acc_viewer'"
        ).fetchone()[0]
        traces = [uuid4(), uuid4()]
        for trace in traces:
            conn.execute(
                "INSERT INTO run (trace_id, user_id, kind, params_hash, budget, status, "
                "completeness, started_at, deadline_at, finished_at) "
                "VALUES (%s,%s,'ext',%s,'{}','succeeded','complete_empty', "
                "now()-interval '182 days',now()-interval '181 days',now()-interval '182 days')",
                (trace, owner, "a" * 64),
            )
        conn.execute(
            "INSERT INTO session (user_id, token_hash, csrf_hash, created_at, last_seen_at, "
            "expires_at, idle_expires_at) VALUES (%s,%s,%s,now()-interval '33 days', "
            "now()-interval '33 days',now()-interval '32 days',now()-interval '32 days')",
            (owner, uuid4().bytes + uuid4().bytes, uuid4().bytes + uuid4().bytes),
        )
    print(json.dumps({"traces": [str(trace) for trace in traces]}))
else:
    raise RuntimeError("unknown fixture control")

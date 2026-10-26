"""S10 journal: real PostgreSQL filtering, keysets, safe DTO and runtime outcomes."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
import test_auth_session as base
from psycopg.types.json import Jsonb
from test_run_s3b4 import _seed_report
from test_targets_s2c2 import _northwind_password

from sqlplus import cursors
from sqlplus.clock import rfc3339
from sqlplus.execution.runs import reap_runs
from sqlplus.keys import decode_master_key

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

JOURNAL = "/api/v1/admin/runs"
NAMES = {"user_login", "report_id", "report_slug", "connection_name"}
STATUS_FIELDS = {
    "trace_id",
    "user_id",
    "revision_id",
    "draft_id",
    "connection_id",
    "kind",
    "status",
    "completeness",
    "started_at",
    "deadline_at",
    "finished_at",
    "row_count",
    "byte_count",
    "duration_ms",
    "error_class",
    "sql_hash",
    "schema_fingerprint_seen",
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
    base.add_user(db_url, "journal.admin", role="admin")
    return auth(client, "journal.admin")


def add_run(
    db_url,
    *,
    trace,
    user,
    started,
    kind="ext",
    connection=None,
    revision=None,
    draft=None,
    status="running",
    completeness=None,
    error=None,
):
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO run (trace_id, user_id, revision_id, draft_id, connection_id, "
            "kind, params_hash, budget, status, completeness, started_at, deadline_at, "
            "finished_at, duration_ms, error_class, sql_hash) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                UUID(int=trace),
                user,
                revision,
                draft,
                connection,
                kind,
                "a" * 64,
                Jsonb({"private-sentinel": "journal-budget-secret"}),
                status,
                completeness,
                started,
                started + timedelta(days=1),
                None if status == "running" else started + timedelta(seconds=1),
                None if status == "running" else 1000,
                error,
                None if kind == "ext" else "b" * 64,
            ),
        )
    return str(UUID(int=trace))


@pytest.fixture
def journal(db_url, clock, admin):
    owner = base.add_user(db_url, "journal.owner", role="author")
    viewer = base.add_user(db_url, "journal.viewer", role="viewer")
    connection, revision = _seed_report(
        db_url, owner_id=owner, viewer_id=viewer, slug="journal-first"
    )
    other_connection, other_revision = _seed_report(
        db_url, owner_id=owner, viewer_id=viewer, slug="journal-second"
    )
    report = base.fetch(
        db_url, "SELECT report_id FROM report_revision WHERE id=%s", (revision,)
    )[0][0]
    base.fetch(
        db_url,
        "INSERT INTO report_draft (report_id, updated_by) VALUES (%s,%s) RETURNING report_id",
        (report, owner),
    )
    started = clock.now - timedelta(seconds=2)
    common = {
        "user": viewer,
        "started": started,
        "connection": connection,
        "revision": revision,
    }
    rows = [
        (0, {"kind": "view", "status": "succeeded", "completeness": "complete"}),
        (1, {"kind": "view", "status": "failed", "error": "timeout"}),
        (
            2,
            {
                "kind": "preview",
                "revision": None,
                "draft": report,
                "status": "failed",
                "error": "schema_drift",
                "started": started + timedelta(microseconds=1),
            },
        ),
        (3, {"kind": "ext", "revision": None, "connection": None}),
        (4, {"kind": "export", "status": "succeeded", "completeness": "truncated"}),
        (5, {"kind": "drill", "status": "cancelled", "error": "cancelled"}),
        (
            6,
            {
                "kind": "ext",
                "revision": None,
                "connection": None,
                "status": "succeeded",
                "completeness": "complete_empty",
            },
        ),
        (7, {"kind": "view", "status": "aborted", "error": "deadline_reaper"}),
        (
            2**128 - 1,
            {
                "kind": "view",
                "user": owner,
                "connection": other_connection,
                "revision": other_revision,
                "status": "succeeded",
                "completeness": "complete",
            },
        ),
    ]
    expected = []
    for trace, changes in rows:
        values = common | changes
        wire_trace = add_run(db_url, trace=trace, **values)
        expected.append((values["started"], wire_trace))
    return {
        "owner": owner,
        "viewer": viewer,
        "connection": connection,
        "revision": revision,
        "report": report,
        "started": started,
        "traces": [trace for _, trace in sorted(expected, reverse=True)],
    }


def listing(client, admin, **params):
    response = client.get(JOURNAL, headers=admin, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_journal_safe_dto_matches_status_and_preserves_nullable_ext(
    db_url, client, admin, journal, capsys
):
    attempts = client.app.state.target_pools.connect_counter.attempts
    body = listing(client, admin)
    assert body["next_cursor"] is None
    assert [row["trace_id"] for row in body["items"]] == journal["traces"]
    for row in body["items"]:
        assert set(row) == STATUS_FIELDS | NAMES
        detail = client.get(f"/api/v1/runs/{row['trace_id']}", headers=admin)
        assert detail.status_code == 200
        assert {
            key: value for key, value in row.items() if key not in NAMES
        } == detail.json()
        assert row["user_login"] in {"journal.owner", "journal.viewer"}
        assert base.TS_RE.fullmatch(row["started_at"])
        assert isinstance(row["user_id"], str)
        if row["kind"] == "ext":
            assert row["report_slug"] is None and row["connection_name"] is None
            assert row["report_id"] is None
        elif row["user_login"] == "journal.owner":
            assert row["report_slug"] == row["connection_name"] == "journal-second"
            assert row["report_id"] not in {None, str(journal["report"])}
        else:
            assert row["report_slug"] == row["connection_name"] == "journal-first"
            assert row["report_id"] == str(journal["report"])
    rendered = str(body) + capsys.readouterr().out
    for secret in (
        "journal-budget-secret",
        "a" * 64,
        "SQLPLUS_TARGET_PASSWORD_S3B4",
        base.PASSWORD,
    ):
        assert secret not in rendered
    assert client.app.state.target_pools.connect_counter.attempts == attempts


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"status": "running"}, [3]),
        ({"status": "failed"}, [2, 1]),
        ({"error_class": "timeout"}, [1]),
        ({"error_class": "deadline_reaper"}, [7]),
        ({"completeness": "truncated"}, [4]),
        ({"completeness": "complete_empty"}, [6]),
        ({"status": "succeeded", "error_class": "timeout"}, []),
        ({"trace_id": str(UUID(int=0))}, [0]),
        ({"trace_id": str(UUID(int=100))}, []),
    ],
)
def test_outcome_filters(client, admin, journal, params, expected):
    assert [row["trace_id"] for row in listing(client, admin, **params)["items"]] == [
        str(UUID(int=value)) for value in expected
    ]


def test_identity_report_and_half_open_time_filters(client, admin, journal):
    for field, value, expected in [
        ("user_id", journal["owner"], [2**128 - 1]),
        ("report_id", journal["report"], [2, 7, 5, 4, 1, 0]),
        ("connection_id", journal["connection"], [2, 7, 5, 4, 1, 0]),
        ("user_id", 9223372036854775807, []),
    ]:
        rows = listing(client, admin, **{field: str(value)})["items"]
        assert [row["trace_id"] for row in rows] == [str(UUID(int=n)) for n in expected]
    instant = rfc3339(journal["started"])
    next_instant = rfc3339(journal["started"] + timedelta(microseconds=1))
    assert listing(client, admin, started_to=instant)["items"] == []
    rows = listing(client, admin, started_from=instant, started_to=next_instant)[
        "items"
    ]
    assert len(rows) == 8 and all(row["started_at"] == instant for row in rows)
    rows = listing(client, admin, started_from=next_instant)["items"]
    assert [row["trace_id"] for row in rows] == [str(UUID(int=2))]
    assert (
        listing(client, admin, started_from=instant, started_to=instant)["items"] == []
    )
    combined = listing(
        client,
        admin,
        user_id=str(journal["viewer"]),
        report_id=str(journal["report"]),
        connection_id=str(journal["connection"]),
        status="failed",
        error_class="schema_drift",
        started_from=next_instant,
    )
    assert [row["trace_id"] for row in combined["items"]] == [str(UUID(int=2))]


def test_signed_keysets_keep_microseconds_ties_and_all_uuid_values(
    db_url, client, admin, journal
):
    first = listing(client, admin, limit=2)
    traces = [row["trace_id"] for row in first["items"]]
    cursor = first["next_cursor"]
    assert cursor
    add_run(
        db_url,
        trace=900,
        user=journal["owner"],
        started=journal["started"] + timedelta(microseconds=2),
    )
    for _ in range(5):
        page = listing(client, admin, limit=2, cursor=cursor)
        traces.extend(row["trace_id"] for row in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert cursor is None
    assert traces == journal["traces"]
    for params in [
        {"cursor": first["next_cursor"] + "x"},
        {"cursor": first["next_cursor"], "status": "succeeded"},
        {"cursor": first["next_cursor"], "started_from": rfc3339(journal["started"])},
    ]:
        base.assert_envelope(
            client.get(JOURNAL, headers=admin, params=params), 400, "invalid_request"
        )
    foreign = listing(client, admin, limit=1)["next_cursor"]
    base.assert_envelope(
        client.get("/api/v1/admin/users", headers=admin, params={"cursor": foreign}),
        400,
        "invalid_request",
    )


@pytest.mark.parametrize(
    "query",
    [
        "unknown=1",
        "status=queued",
        "status=failed&status=running",
        "error_class=internal",
        "error_class=",
        "completeness=partial",
        "user_id=0",
        "user_id=01",
        "user_id=-1",
        "report_id=9223372036854775808",
        "connection_id=1.0",
        "user_id=" + "9" * 500,
        "trace_id=bad",
        "trace_id=FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF",
        "trace_id=",
        "started_from=2026-01-01",
        "started_to=2026-01-01T00:00:00",
        "started_from=infinity",
        "started_from=2026-02-30T00:00:00Z",
        "started_from=2026-01-01T00:00:00%2B01:00",
        "started_from=2026-01-01T00:00:00.1234567Z",
        "started_from=",
        "started_from=2026-01-02T00:00:00Z&started_to=2026-01-01T00:00:00Z",
        "limit=0",
        "limit=101",
        "limit=1&limit=2",
        "limit=1.5",
        "limit=" + "9" * 500,
        "cursor=",
        "cursor=bad",
        "user_id=1&user_id=2",
    ],
)
def test_invalid_query_is_400(client, admin, query):
    base.assert_envelope(
        client.get(JOURNAL + "?" + query, headers=admin), 400, "invalid_request"
    )


@pytest.mark.parametrize("role", [None, "author", "viewer"])
def test_guard_precedes_query_validation(db_url, client, role):
    headers = {}
    if role:
        base.add_user(db_url, "journal.other", role=role)
        headers = auth(client, "journal.other")
    base.assert_envelope(
        client.get(JOURNAL + "?limit=bad", headers=headers),
        401 if role is None else 403,
        "unauthenticated" if role is None else "denied",
    )


def test_empty_list_and_default_and_max_limits(db_url, client, admin, clock):
    assert listing(client, admin) == {"items": [], "next_cursor": None}
    user = base.add_user(db_url, "journal.many")
    for trace in range(101):
        add_run(db_url, trace=trace, user=user, started=clock.now)
    assert len(listing(client, admin)["items"]) == 50
    first = listing(client, admin, limit=100)
    assert len(first["items"]) == 100 and first["next_cursor"]
    last = listing(client, admin, limit=100, cursor=first["next_cursor"])
    assert [row["trace_id"] for row in last["items"]] == [str(UUID(int=0))]
    assert last["next_cursor"] is None


def test_foreign_and_invalid_signed_cursor_are_400(client, admin):
    master = decode_master_key(client.app.state.settings.secret_key.get_secret_value())
    filters = dict.fromkeys(
        (
            "user_id",
            "report_id",
            "connection_id",
            "status",
            "error_class",
            "completeness",
            "trace_id",
            "started_from",
            "started_to",
        )
    )
    for endpoint, key in [
        ("admin.users", ("anything", 1)),
        ("admin.runs", ("invalid-date", 1)),
        ("admin.runs", ("2026-01-01T00:00:00.000000Z", 2**128 + 1)),
    ]:
        cursor = cursors.encode(master, endpoint, filters, key)
        base.assert_envelope(
            client.get(JOURNAL, headers=admin, params={"cursor": cursor}),
            400,
            "invalid_request",
        )


@pytest.mark.parametrize("timeout", [False, True])
def test_real_execution_is_visible_to_admin(
    db_url, client, admin, monkeypatch, timeout
):
    monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S3B4", _northwind_password())
    user = base.add_user(db_url, "journal.runner", role="viewer")
    sql_text = "SELECT 1::integer AS id"
    if timeout:
        sql_text += " FROM (SELECT pg_sleep(0.5)) AS delay"
    _seed_report(db_url, owner_id=user, viewer_id=user, sql_text=sql_text)
    owner_headers = auth(client, "journal.runner")
    response = client.post(
        "/api/v1/reports/s3b4-report/run",
        headers=owner_headers,
        json={"parameters": {}, "timeout_ms": 100 if timeout else 1000},
    )
    assert response.status_code in ({200, 504} if timeout else {200}), response.text
    trace = response.headers["X-SQLplus-Trace-Id"]
    rows = listing(client, admin, trace_id=trace)["items"]
    assert len(rows) == 1
    assert rows[0]["user_login"] == "journal.runner"
    assert rows[0]["status"] == ("failed" if timeout else "succeeded")
    assert rows[0]["error_class"] == ("timeout" if timeout else None)
    assert rows[0]["row_count"] == (0 if timeout else 1)
    base.assert_envelope(client.get(JOURNAL, headers=owner_headers), 403, "denied")


def test_real_reaper_outcome_is_visible(db_url, client, admin, clock):
    user = base.add_user(db_url, "journal.reaped")
    trace = add_run(db_url, trace=77, user=user, started=clock.now - timedelta(days=2))
    with psycopg.connect(db_url) as conn:
        reap_runs(conn)
    rows = listing(client, admin, status="aborted", error_class="deadline_reaper")[
        "items"
    ]
    assert len(rows) == 1 and rows[0]["trace_id"] == trace
    assert rows[0]["finished_at"] is not None
    assert rows[0]["completeness"] is None

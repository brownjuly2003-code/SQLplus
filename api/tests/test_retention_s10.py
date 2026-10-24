"""SEC-S10-03: bounded retention against real PostgreSQL."""

from datetime import timedelta

import psycopg
import pytest
import test_auth_session as base
from test_admin_runs_s10 import add_run, auth
from test_run_s3b4 import _seed_report

from sqlplus.clock import rfc3339

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client
PURGE = "/api/v1/admin/retention/purge"


@pytest.fixture
def admin(db_url, client):
    base.add_user(db_url, "retention.admin", role="admin")
    return auth(client, "retention.admin")


def test_run_batches_and_dry_run(db_url, client, clock, admin):
    owner = base.add_user(db_url, "retention.owner")
    cutoff = clock() - timedelta(days=180)
    for trace, finished in [
        (1, cutoff - timedelta(seconds=1)),
        (2, cutoff - timedelta(days=1)),
        (3, cutoff),
    ]:
        add_run(
            db_url,
            trace=trace,
            user=owner,
            started=finished - timedelta(seconds=1),
            status="succeeded",
            completeness="complete",
        )
    add_run(db_url, trace=4, user=owner, started=cutoff - timedelta(days=1))
    request = {"entity": "run", "batch_size": 1, "dry_run": True}
    response = client.post(PURGE, headers=admin, json=request)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "entity": "run",
        "keep_days": 180,
        "cutoff": rfc3339(cutoff),
        "matched": 1,
        "deleted": 0,
        "has_more": True,
    }
    assert base.fetch(db_url, "SELECT count(*) FROM run")[0][0] == 4
    request["dry_run"] = False
    for remaining in [True, False]:
        result = client.post(PURGE, headers=admin, json=request)
        assert result.status_code == 200, result.text
        assert result.json()["deleted"] == 1
        assert result.json()["has_more"] is remaining
    assert len(base.fetch(db_url, "SELECT trace_id FROM run")) == 2
    assert client.post(PURGE, headers=admin, json=request).json()["matched"] == 0


def test_sessions_use_effective_expiry_not_revocation(db_url, client, clock, admin):
    cutoff = clock() - timedelta(days=30)
    owner = base.add_user(db_url, "retention.sessions")
    with psycopg.connect(db_url) as conn:
        for index, expiry, idle in [
            (1, cutoff - timedelta(seconds=1), clock()),
            (2, clock(), cutoff - timedelta(seconds=1)),
            (3, cutoff, clock()),
            (4, clock() + timedelta(days=1), clock() + timedelta(hours=1)),
        ]:
            conn.execute(
                "INSERT INTO session (user_id, token_hash, csrf_hash, created_at, last_seen_at, expires_at, idle_expires_at, revoked_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    owner,
                    bytes([index]) * 32,
                    bytes([index]) * 32,
                    cutoff - timedelta(days=1),
                    cutoff - timedelta(days=1),
                    expiry,
                    idle,
                    cutoff - timedelta(days=1),
                ),
            )
    response = client.post(PURGE, headers=admin, json={"entity": "session"})
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] == 2
    assert response.json()["has_more"] is False
    assert (
        len(base.fetch(db_url, "SELECT id FROM session WHERE user_id=%s", (owner,)))
        == 2
    )


def test_guard_order(db_url, client, admin):
    assert (
        client.post(
            PURGE, headers={"Cookie": admin["Cookie"]}, json={"entity": "run"}
        ).status_code
        == 403
    )
    for role in ["viewer", "author"]:
        base.add_user(db_url, role, role=role)
        response = client.post(
            PURGE, headers=auth(client, role), json={"entity": "run"}
        )
        assert response.status_code == 403
        assert response.json()["error_class"] == "denied"
    client.cookies.clear()
    assert client.post(PURGE, json={"entity": "run"}).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"entity": "other"},
        {"entity": "run", "batch_size": True},
        {"entity": "run", "batch_size": 0},
        {"entity": "run", "batch_size": 10001},
        {"entity": "run", "dry_run": "true"},
        {"entity": "run", "cutoff": "2020-01-01"},
    ],
)
def test_invalid_body(client, admin, body):
    assert client.post(PURGE, headers=admin, json=body).status_code == 400


def test_missing_policy_fails_closed(db_url, client, admin):
    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM retention_policy WHERE entity='run'")
    assert client.post(PURGE, headers=admin, json={"entity": "run"}).status_code == 503


def test_locked_run_is_skipped(db_url, client, clock, admin):
    owner = base.add_user(db_url, "retention.lock")
    trace = add_run(
        db_url,
        trace=5,
        user=owner,
        started=clock() - timedelta(days=181),
        status="succeeded",
        completeness="complete",
    )
    with psycopg.connect(db_url) as conn:
        conn.execute("SELECT trace_id FROM run WHERE trace_id=%s FOR UPDATE", (trace,))
        response = client.post(PURGE, headers=admin, json={"entity": "run"})
        assert response.status_code == 200, response.text
        assert response.json()["deleted"] == 0
        assert response.json()["has_more"] is True
    assert (
        client.post(PURGE, headers=admin, json={"entity": "run"}).json()["deleted"] == 1
    )


def test_policy_and_immutable_history(db_url, client, clock, admin):
    owner = base.add_user(db_url, "retention.history")
    connection, revision = _seed_report(db_url, owner_id=owner, viewer_id=owner)
    history = {
        table: base.fetch(db_url, f"SELECT * FROM {table}")
        for table in ("report_revision", "revision_column", "publication_event")
    }
    with psycopg.connect(db_url) as conn:
        conn.execute("UPDATE retention_policy SET keep_days=1 WHERE entity='run'")
    for index, status in enumerate(("succeeded", "failed", "cancelled", "aborted"), 10):
        add_run(
            db_url,
            trace=index,
            user=owner,
            kind="view",
            connection=connection,
            revision=revision,
            started=clock() - timedelta(days=2),
            status=status,
            completeness="complete" if status == "succeeded" else None,
            error={
                "failed": "timeout",
                "cancelled": "cancelled",
                "aborted": "deadline_reaper",
            }.get(status),
        )
    response = client.post(
        PURGE, headers={"Cookie": admin["Cookie"]}, json={"entity": "run"}
    )
    assert response.status_code == 403
    assert response.json()["error_class"] == "csrf"
    assert base.fetch(db_url, "SELECT count(*) FROM run")[0][0] == 4
    result = client.post(PURGE, headers=admin, json={"entity": "run"})
    assert result.status_code == 200, result.text
    assert result.json()["keep_days"] == 1
    assert result.json()["deleted"] == 4
    for table, rows in history.items():
        assert base.fetch(db_url, f"SELECT * FROM {table}") == rows

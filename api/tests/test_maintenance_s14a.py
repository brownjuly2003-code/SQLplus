"""S14a2: `sqlplus maintenance reap` and `purge`, the commands a timer runs.

The reaper finishes runs no live watcher owns: a crashed worker, or a cleanup
that outlasted the shutdown wait (S14a1). Purge loops over the batches of the
admin route, whose semantics test_retention_s10 holds; here the loop, its
bound, a row another purge holds, and the operator CLI contract.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
import test_auth_session as base
from test_admin_runs_s10 import add_run

from sqlplus.clock import utc_now
from sqlplus.execution.runs import reap_runs

db_url = base.db_url
run_cli = s2b3.run_cli


def _old_runs(url: str, owner: int, traces: range) -> None:
    # Finished two days before the 180-day run cutoff.
    started = utc_now() - timedelta(days=182)
    for trace in traces:
        add_run(
            url,
            trace=trace,
            user=owner,
            started=started + timedelta(seconds=trace),
            status="succeeded",
            completeness="complete",
        )


def _traces(url: str) -> list[int]:
    rows = base.fetch(url, "SELECT trace_id FROM run ORDER BY trace_id")
    return [UUID(str(row[0])).int for row in rows]


def _lines(out: str) -> dict[str, dict[str, object]]:
    lines = [json.loads(line) for line in out.splitlines()]
    return {line["entity"]: line for line in lines}


def test_reap_aborts_only_running_runs_past_their_deadline(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.reap")
    now = utc_now()
    # add_run puts deadline_at one day after started_at.
    add_run(db_url, trace=1, user=owner, started=now - timedelta(days=2))
    add_run(db_url, trace=2, user=owner, started=now - timedelta(hours=1))
    add_run(
        db_url,
        trace=3,
        user=owner,
        started=now - timedelta(days=2),
        status="succeeded",
        completeness="complete",
    )
    before = base.fetch(
        db_url, "SELECT finished_at FROM run WHERE trace_id=%s", (UUID(int=3),)
    )
    code, out, err = run_cli(["maintenance", "reap"], monkeypatch)
    assert (code, out, err) == (0, "1\n", "")
    rows = base.fetch(
        db_url,
        "SELECT trace_id, status, completeness, error_class, finished_at IS NOT NULL"
        " FROM run ORDER BY trace_id",
    )
    assert [(UUID(str(r[0])).int, *r[1:]) for r in rows] == [
        (1, "aborted", None, "deadline_reaper", True),
        (2, "running", None, None, False),
        (3, "succeeded", "complete", None, True),
    ]
    assert (
        base.fetch(
            db_url, "SELECT finished_at FROM run WHERE trace_id=%s", (UUID(int=3),)
        )
        == before
    )
    assert run_cli(["maintenance", "reap"], monkeypatch) == (0, "0\n", "")


def test_purge_deletes_past_retention_in_batches(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.purge")
    now = utc_now()
    _old_runs(db_url, owner, range(1, 4))
    add_run(
        db_url,
        trace=4,
        user=owner,
        started=now - timedelta(days=1),
        status="succeeded",
        completeness="complete",
    )
    # Running rows are never purged, however old (the reaper finishes them).
    add_run(db_url, trace=5, user=owner, started=now - timedelta(days=182))
    with psycopg.connect(db_url) as conn:
        for index, expiry in [
            (1, now - timedelta(days=31)),
            (2, now + timedelta(hours=1)),
        ]:
            conn.execute(
                "INSERT INTO session (user_id, token_hash, csrf_hash, created_at,"
                " last_seen_at, expires_at, idle_expires_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    owner,
                    bytes([index]) * 32,
                    bytes([index + 10]) * 32,
                    now - timedelta(days=40),
                    now - timedelta(days=40),
                    expiry,
                    expiry,
                ),
            )
    code, out, err = run_cli(["maintenance", "purge", "--batch-size", "2"], monkeypatch)
    assert (code, err) == (0, "")
    lines = _lines(out)
    assert list(lines) == ["run", "session"]
    for entity, keep_days in [("run", 180), ("session", 30)]:
        cutoff = datetime.fromisoformat(str(lines[entity].pop("cutoff")))
        assert abs(cutoff - (now - timedelta(days=keep_days))) < timedelta(minutes=5)
    assert lines == {
        "run": {
            "entity": "run",
            "keep_days": 180,
            "batches": 2,
            "matched": 3,
            "deleted": 3,
            "has_more": False,
        },
        "session": {
            "entity": "session",
            "keep_days": 30,
            "batches": 1,
            "matched": 1,
            "deleted": 1,
            "has_more": False,
        },
    }
    assert _traces(db_url) == [4, 5]
    sessions = base.fetch(db_url, "SELECT token_hash FROM session")
    assert sessions == [(bytes([2]) * 32,)]


def test_purge_stops_at_max_batches_and_the_next_run_goes_on(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.bound")
    _old_runs(db_url, owner, range(1, 4))
    argv = ["maintenance", "purge", "--batch-size", "1", "--max-batches", "2"]
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, err) == (0, "")
    run = _lines(out)["run"]
    assert (run["batches"], run["deleted"], run["has_more"]) == (2, 2, True)
    assert _traces(db_url) == [3]
    code, out, _ = run_cli(argv, monkeypatch)
    run = _lines(out)["run"]
    assert (code, run["batches"], run["deleted"], run["has_more"]) == (0, 1, 1, False)
    assert _traces(db_url) == []


def test_purge_dry_run_counts_one_batch_and_deletes_nothing(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.dry")
    _old_runs(db_url, owner, range(1, 4))
    code, out, err = run_cli(
        ["maintenance", "purge", "--dry-run", "--batch-size", "2"], monkeypatch
    )
    assert (code, err) == (0, "")
    run = _lines(out)["run"]
    assert (run["batches"], run["matched"], run["deleted"]) == (1, 2, 0)
    assert run["has_more"] is True
    assert _traces(db_url) == [1, 2, 3]


def test_purge_leaves_a_row_another_purge_holds(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.locked")
    _old_runs(db_url, owner, range(1, 3))
    with psycopg.connect(db_url) as locker:
        locker.execute("SELECT 1 FROM run WHERE trace_id=%s FOR UPDATE", (UUID(int=1),))
        code, out, err = run_cli(
            ["maintenance", "purge", "--batch-size", "1"], monkeypatch
        )
    assert (code, err) == (0, "")
    run = _lines(out)["run"]
    # The second batch meets only the locked row: the loop ends, it does not
    # spin up to --max-batches.
    assert (run["batches"], run["deleted"], run["has_more"]) == (2, 1, True)
    assert _traces(db_url) == [1]


def test_purge_without_policy_fails_closed_after_what_it_did(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = base.add_user(db_url, "maintenance.policy")
    _old_runs(db_url, owner, range(1, 2))
    with psycopg.connect(db_url) as conn:
        conn.execute("DELETE FROM retention_policy WHERE entity='session'")
    code, out, err = run_cli(["maintenance", "purge"], monkeypatch)
    assert code == 1
    assert err == "sqlplus: maintenance purge: no retention policy for session\n"
    assert _lines(out)["run"]["deleted"] == 1
    assert list(_lines(out)) == ["run"]


@pytest.mark.parametrize("command", ["reap", "purge"])
def test_unreachable_assist_is_the_unavailable_line(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli(["maintenance", command], monkeypatch)
    assert (code, out) == (1, "")
    assert (
        err == f"sqlplus: maintenance {command}: the assist database is unavailable\n"
    )
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1"):
        assert secret not in err


@pytest.mark.parametrize("option", ["--batch-size", "--max-batches"])
@pytest.mark.parametrize("value", ["0", "+2", " 2", "2_0", "02", "10001", "x"])
def test_counts_are_canonical_digits_up_to_10000(
    monkeypatch: pytest.MonkeyPatch, option: str, value: str
) -> None:
    code, out, err = run_cli(["maintenance", "purge", option, value], monkeypatch)
    assert (code, out) == (2, "")
    assert err == (
        "sqlplus maintenance purge: invalid arguments;"
        " see sqlplus maintenance purge --help\n"
    )


def test_false_reject_control_largest_counts_are_accepted(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = ["maintenance", "purge", "--dry-run"]
    argv += ["--batch-size", "10000", "--max-batches", "10000"]
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, err) == (0, "")
    assert list(_lines(out)) == ["run", "session"]


class _Reaper:
    """clock_timestamp() in the session TimeZone; records the cutoff."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.cutoff: object = None
        self._rows: list[tuple[object, ...]] = []

    def execute(self, query: str, params: tuple[object, ...] = ()) -> _Reaper:
        if params:
            self.cutoff = params[0]
            self._rows = []
        else:
            self._rows = [(self.now,)]
        return self

    def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows

    def commit(self) -> None:
        return

    def rollback(self) -> None:
        return


def test_reap_cutoff_is_absolute_time_just_after_clocks_spring_forward() -> None:
    """Five seconds before 03:00:02 EDT is 02:59:57 EDT, not an hour later.

    psycopg returns clock_timestamp() in the session TimeZone. Wall-clock
    arithmetic lands in the skipped hour, which reads as EST: the cutoff
    would pass the deadline of every run due within the next hour.
    """
    now = datetime(2027, 3, 14, 3, 0, 2, tzinfo=ZoneInfo("America/New_York"))
    conn = _Reaper(now)
    assert reap_runs(conn) == []
    assert conn.cutoff == datetime(2027, 3, 14, 6, 59, 57, tzinfo=timezone.utc)

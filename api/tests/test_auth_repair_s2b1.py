"""S2b1 review regressions (F-S2b1-1, F-S2b1-2, F-S2b1-5).

Reuses the fixtures and helpers of test_auth_session without re-collecting
its tests.
"""

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
import test_auth_session as base
from fastapi.testclient import TestClient
from psycopg.pq import TransactionStatus

import sqlplus.sessions

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ManualClock = base.ManualClock


# --- F-S2b1-1: the clock is read after the session row is locked ------------


def test_delayed_refresh_never_revives_expired_session(
    db_url: str,
    client: TestClient,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base.add_user(db_url)
    t0 = clock.now
    token = base.issued_cookie(base.do_login(client))

    reached = threading.Event()
    release = threading.Event()
    original = sqlplus.sessions._refresh_idle
    held = []

    async def held_refresh(*args, **kwargs):
        if not held:
            held.append(True)
            reached.set()
            await asyncio.to_thread(release.wait, 30)
        return await original(*args, **kwargs)

    monkeypatch.setattr(sqlplus.sessions, "_refresh_idle", held_refresh)

    clock.set(t0 + timedelta(minutes=29))
    result: list = []

    def request_a() -> None:
        result.append(base.get(client, base.ME, token))

    thread = threading.Thread(target=request_a)
    thread.start()
    assert reached.wait(30), "request A never reached the idle refresh"
    before = base.sessions(db_url)[0]

    clock.set(before[6])  # now == idle_expires_at
    base.assert_envelope(
        base.get(client, base.ME, token), 401, "unauthenticated"
    )  # request B

    release.set()
    thread.join(timeout=30)
    assert not thread.is_alive()
    base.assert_envelope(result[0], 401, "unauthenticated")

    base.assert_envelope(base.get(client, base.ME, token), 401, "unauthenticated")
    assert base.sessions(db_url)[0] == before


# --- F-S2b1-5: the guard decides while the row lock is held -----------------


def test_guard_decides_inside_the_locking_transaction(
    db_url: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    base.add_user(db_url)
    token = base.issued_cookie(base.do_login(client))
    real_connection = sqlplus.sessions.assist_connection
    real_is_active = sqlplus.sessions.is_active
    connections: list = []
    states: list = []

    @asynccontextmanager
    async def spy_connection(pool):
        async with real_connection(pool) as conn:
            connections.append(conn)
            yield conn

    def spy_is_active(*args):
        states.append(connections[-1].info.transaction_status)
        return real_is_active(*args)

    monkeypatch.setattr(sqlplus.sessions, "assist_connection", spy_connection)
    monkeypatch.setattr(sqlplus.sessions, "is_active", spy_is_active)
    assert base.get(client, base.ME, token).status_code == 200
    # Session stage and idle refresh: both decisions inside the open
    # transaction that took FOR SHARE / FOR UPDATE on the session row.
    assert states == [TransactionStatus.INTRANS, TransactionStatus.INTRANS]


# --- F-S2b1-2: one documented 1 MiB cap on strict JSON bodies --------------

MAX_BODY_BYTES = 1024 * 1024


def test_false_reject_control_whitespace_padded_login(
    db_url: str, client: TestClient
) -> None:
    password = "p" * 1023 + "Ω"
    base.add_user(db_url, "Bob.Case", password)
    body = (
        b" " * 65536 + json.dumps({"login": "bOB.cASE", "password": password}).encode()
    )
    response = client.post(
        base.LOGIN, content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["login"] == "Bob.Case"


def test_body_at_cap_is_parsed_and_over_cap_is_400(
    db_url: str, client: TestClient
) -> None:
    base.add_user(db_url)
    compact = json.dumps({"login": base.USER_LOGIN, "password": base.PASSWORD}).encode()
    at_cap = b" " * (MAX_BODY_BYTES - len(compact)) + compact
    assert len(at_cap) == MAX_BODY_BYTES
    response = client.post(
        base.LOGIN, content=at_cap, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 200, response.text

    over = b" " * (MAX_BODY_BYTES + 1 - len(compact)) + compact
    assert len(over) == MAX_BODY_BYTES + 1
    response = client.post(
        base.LOGIN, content=over, headers={"Content-Type": "application/json"}
    )
    body = base.assert_envelope(response, 400, "invalid_request")
    assert body["details"] == {"message_key": "request.invalid"}

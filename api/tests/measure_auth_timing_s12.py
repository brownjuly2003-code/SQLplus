"""S12-AUTH-01 timing measurement; prints numbers, asserts no thresholds.

Not collected by default (the name does not match test_*.py): run it by path,
on the iMac through the harness:

    bash .myflow/orchestrator/imac_e2e.sh --api-pytest \
        tests/measure_auth_timing_s12.py -s

Every failed login answers the same 401; what is left to compare is time.
Four kinds of failure are timed in-process (no network noise, so any gap is
easier to see than from outside), interleaved round by round: an unknown
login, an inactive user, a locked user and a wrong password of an unlocked
user. Once with the production Argon2id parameters, once with a cheap hasher
that leaves only the database part. A parallel burst compares four attempts
at once on a locked login with four on an unknown one.
"""

from __future__ import annotations

import statistics
import threading
import time
from datetime import timedelta

import psycopg
import pytest
import test_auth_session as base
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sqlplus.passwords import Passwords

windows_selector = base.windows_selector
db_url = base.db_url
clock = base.clock
app = base.app
client = base.client

ROUNDS = 60
BURST = 4
BURST_ROUNDS = 15
KINDS = ("unknown", "inactive", "locked", "wrong")


STATUSES: dict[str, set[int]] = {}


def timed(client: TestClient, login: str, password: str) -> float:
    started = time.perf_counter()
    response = base.do_login(client, login=login, password=password)
    elapsed = time.perf_counter() - started
    # 423 only on a tree before S12-AUTH-01 (the baseline run).
    assert response.status_code in (401, 423), response.text
    STATUSES.setdefault(login, set()).add(response.status_code)
    return elapsed * 1000


def summary(name: str, login: str, samples: list[float], reference: float) -> str:
    q = statistics.quantiles(samples, n=10)
    median = statistics.median(samples)
    status = "/".join(str(code) for code in sorted(STATUSES[login]))
    return (
        f"{name:>9} {status:>7}  median {median:8.2f}  p10 {q[0]:8.2f}"
        f"  p90 {q[-1]:8.2f}  stdev {statistics.stdev(samples):7.2f}"
        f"  Δmedian {median - reference:+7.2f}"
    )


@pytest.mark.parametrize(
    "hasher",
    [
        pytest.param(None, id="argon2-default"),
        pytest.param(
            PasswordHasher(time_cost=1, memory_cost=8, parallelism=1), id="cheap"
        ),
    ],
)
def test_measure_sequential_failures(
    db_url: str, app: FastAPI, client: TestClient, clock, hasher
) -> None:
    passwords = Passwords(hasher)
    app.state.passwords = passwords
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash,"
            " is_active, failed_attempts, locked_until) VALUES"
            " ('timing-inactive', 'T', 'viewer', %(h)s, false, 0, NULL),"
            " ('timing-locked', 'T', 'viewer', %(h)s, true, 5, %(until)s),"
            " ('timing-wrong', 'T', 'viewer', %(h)s, true, 0, NULL)",
            {
                "h": passwords.hash(base.PASSWORD),
                "until": clock.now + timedelta(days=1),
            },
        )
    logins = {
        "unknown": "timing-unknown",
        "inactive": "timing-inactive",
        "locked": "timing-locked",
        "wrong": "timing-wrong",
    }
    for kind in KINDS:  # warm-up: pools, the dummy hash, caches
        timed(client, logins[kind], "wrong-password")
    samples: dict[str, list[float]] = {kind: [] for kind in KINDS}
    with psycopg.connect(db_url, autocommit=True) as conn:
        for n in range(ROUNDS):
            order = KINDS[n % 4 :] + KINDS[: n % 4]
            for kind in order:
                # The unlocked user never reaches the lock: reset outside timing.
                conn.execute(
                    "UPDATE app_user SET failed_attempts = 0, locked_until = NULL"
                    " WHERE login = 'timing-wrong'"
                )
                samples[kind].append(timed(client, logins[kind], "wrong-password"))
    reference = statistics.median(samples["unknown"])
    label = "production" if hasher is None else "cheap"
    print(f"\n[S12-AUTH-01 timing] hasher={label} rounds={ROUNDS} ms")
    for kind in KINDS:
        print(summary(kind, logins[kind], samples[kind], reference))


def test_measure_parallel_burst(db_url: str, app: FastAPI, client: TestClient, clock):
    app.state.passwords = Passwords()
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash,"
            " is_active, failed_attempts, locked_until) VALUES"
            " ('burst-locked', 'T', 'viewer', %(h)s, true, 5, %(until)s),"
            " ('burst-wrong', 'T', 'viewer', %(h)s, true, 0, NULL)",
            {
                "h": app.state.passwords.hash(base.PASSWORD),
                "until": clock.now + timedelta(days=1),
            },
        )
    logins = {
        "unknown": "burst-unknown",
        "locked": "burst-locked",
        "wrong": "burst-wrong",
    }

    def burst(login: str) -> float:
        barrier = threading.Barrier(BURST)

        def one() -> None:
            barrier.wait()
            timed(client, login, "wrong-password")

        threads = [threading.Thread(target=one) for _ in range(BURST)]
        started = time.perf_counter()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return (time.perf_counter() - started) * 1000

    kinds = tuple(logins)
    samples: dict[str, list[float]] = {kind: [] for kind in kinds}
    with psycopg.connect(db_url, autocommit=True) as conn:
        for n in range(BURST_ROUNDS + 1):
            order = kinds[n % 3 :] + kinds[: n % 3]
            for kind in order:
                # Four wrong attempts stay under the lock: reset outside timing.
                conn.execute(
                    "UPDATE app_user SET failed_attempts = 0, locked_until = NULL"
                    " WHERE login = 'burst-wrong'"
                )
                elapsed = burst(logins[kind])
                if n:  # round 0 is the warm-up
                    samples[kind].append(elapsed)
    reference = statistics.median(samples["unknown"])
    print(f"\n[S12-AUTH-01 burst] {BURST} parallel attempts, {BURST_ROUNDS} rounds, ms")
    for kind in kinds:
        print(summary(kind, logins[kind], samples[kind], reference))

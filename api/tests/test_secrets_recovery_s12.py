"""S12-CRYPTO-01: rotation that dies mid-way, moved envelopes, file backup.

`secrets rotate` runs as a real child process. A BEFORE UPDATE trigger on
`extension` waits for an advisory lock the test holds, so the child stops in
its update phase: every connection row is already re-encrypted inside its
transaction and nothing is committed. The child is then killed (a crashed
operator process) or its backend terminated (a lost server session); every
envelope stays on the old version and the same rotation run again succeeds.

The file backup goes through the server's own pg_dump and pg_restore
(`pg_config` view), so the binaries match the server version.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest
import test_auth_session as base
import test_secrets_rotate_s2c1 as s2c1
from conftest import SENTINEL_SECRET_KEY
from pgutil import require_postgres, throwaway_database
from psycopg.types.json import Jsonb

from sqlplus import secrets as secret_store

db_url = base.db_url

APP_NAME = "sqlplus_s12_rotate_crash"
# Any advisory key other than secret_store.MAINTENANCE_LOCK_KEY.
HOLD_KEY = 5312001
DEADLINE_S = 60.0
Crash = Callable[[subprocess.Popen[bytes], int, psycopg.Connection], None]
NEW = secret_store.Keyring(s2c1.NEW_MASTER, 2)
ROTATED = "rotated key_version 1 -> 2: connections=3 extensions=1\n"
OPEN_FAILED = (
    "sqlplus: secrets rotate: an envelope does not open with the current key;"
    " nothing was changed\n"
)
SECRETS = (
    SENTINEL_SECRET_KEY,
    s2c1.NEW_KEY,
    s2c1.PASSWORD,
    s2c1.AUTH_TOKEN,
    s2c1.NEW_ENV,
    "sqlplus:v1:",
)


def _plaintext(table: str) -> dict:
    if table == "connection":
        return {"password": s2c1.PASSWORD}
    return {"token": s2c1.AUTH_TOKEN}


def _assert_old_keyring(url: str, before: list[tuple]) -> None:
    """Rows equal `before`: version 1, each opens with the old key."""
    assert s2c1.snapshot(url) == before
    envelopes = s2c1.local_envelopes(url)
    assert len(envelopes) == 4
    for table, row_id, column, envelope in envelopes:
        assert envelope["key_version"] == 1
        opened = secret_store.open(s2c1.CURRENT, table, row_id, column, envelope)
        assert opened == _plaintext(table)


def _assert_new_keyring(url: str) -> None:
    envelopes = s2c1.local_envelopes(url)
    assert len(envelopes) == 4
    for table, row_id, column, envelope in envelopes:
        assert envelope["key_version"] == 2
        assert secret_store.open(NEW, table, row_id, column, envelope) == _plaintext(
            table
        )


# --- Crash mid-rotation ------------------------------------------------------------


def _install_hold(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            "CREATE FUNCTION s12_hold_rotation() RETURNS trigger LANGUAGE plpgsql AS"
            f" $$BEGIN PERFORM pg_advisory_xact_lock_shared({HOLD_KEY});"
            " RETURN NEW; END$$"
        )
        conn.execute(
            "CREATE TRIGGER s12_hold_rotation BEFORE UPDATE ON extension"
            " FOR EACH ROW EXECUTE FUNCTION s12_hold_rotation()"
        )


def _drop_hold(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute("DROP TRIGGER s12_hold_rotation ON extension")
        conn.execute("DROP FUNCTION s12_hold_rotation()")


def _start_rotate(url: str) -> subprocess.Popen[bytes]:
    env = dict(os.environ)
    env.update(
        {
            "SQLPLUS_DATABASE_URL": url,
            s2c1.NEW_ENV: s2c1.NEW_KEY,
            # libpq takes application_name from here: finds the child's backend.
            "PGAPPNAME": APP_NAME,
        }
    )
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "sqlplus.cli",
            "secrets",
            "rotate",
            "--new-key-version",
            "2",
            "--new-key-env",
            s2c1.NEW_ENV,
        ],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _held_backend(url: str, child: subprocess.Popen[bytes]) -> int:
    """The pid of the child's backend once it waits inside UPDATE extension.

    The extension rows come after every connection row (`_ROTATE_SQL` order),
    so at this point all connection envelopes are rewritten, uncommitted.
    """
    deadline = time.monotonic() + DEADLINE_S
    while time.monotonic() < deadline:
        if child.poll() is not None:
            pytest.fail(f"rotate exited before the update phase: {child.returncode}")
        rows = base.fetch(
            url,
            "SELECT pid, query FROM pg_stat_activity"
            " WHERE application_name = %s AND wait_event_type = 'Lock'"
            " AND wait_event = 'advisory'",
            (APP_NAME,),
        )
        if rows:
            [(pid, query)] = rows
            assert query.startswith("UPDATE extension SET auth_ref")
            return int(pid)
        time.sleep(0.05)
    pytest.fail("rotate never reached the update phase")


def _wait_backend_gone(url: str, pid: int) -> None:
    deadline = time.monotonic() + DEADLINE_S
    while base.fetch(url, "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (pid,)):
        if time.monotonic() > deadline:
            pytest.fail("the rotate backend outlived its client")
        time.sleep(0.05)


def _crash_mid_rotation(url: str, crash: Crash) -> tuple[int, bytes, bytes]:
    """Run rotate up to the held UPDATE, apply `crash(child, pid, holder)`."""
    with psycopg.connect(url, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (HOLD_KEY,))
        child = _start_rotate(url)
        try:
            pid = _held_backend(url, child)
            crash(child, pid, holder)
            out, err = child.communicate(timeout=DEADLINE_S)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
        # A backend killed mid-statement may still finish the UPDATE; its
        # transaction ends without a commit when it finds the client gone.
        holder.execute("SELECT pg_advisory_unlock(%s)", (HOLD_KEY,))
        _wait_backend_gone(url, pid)
    for secret in SECRETS:
        assert secret.encode() not in out
        assert secret.encode() not in err
    return child.returncode, out, err


def _kill_client(
    child: subprocess.Popen[bytes], _pid: int, _holder: psycopg.Connection
) -> None:
    child.kill()


def _terminate_backend(
    _child: subprocess.Popen[bytes], pid: int, holder: psycopg.Connection
) -> None:
    holder.execute("SELECT pg_terminate_backend(%s)", (pid,))


def test_killed_rotate_process_commits_nothing(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s2c1.build_fixture(db_url)
    before = s2c1.snapshot(db_url)
    sentinels = s2c1.fixture_sentinels(db_url)
    _install_hold(db_url)

    code, out, _err = _crash_mid_rotation(db_url, _kill_client)
    assert code != 0
    assert out == b""
    _assert_old_keyring(db_url, before)

    _drop_hold(db_url)
    result = s2c1.rotate(monkeypatch, caplog, db_url, "2", sentinels=sentinels)
    assert result == (0, ROTATED, "")
    _assert_new_keyring(db_url)


def test_lost_backend_mid_rotation_fails_closed(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s2c1.build_fixture(db_url)
    before = s2c1.snapshot(db_url)
    sentinels = s2c1.fixture_sentinels(db_url)
    _install_hold(db_url)

    code, out, err = _crash_mid_rotation(db_url, _terminate_backend)
    assert code == 1
    assert out == b""
    assert err.decode("utf-8").replace("\r\n", "\n") == (
        "sqlplus: secrets rotate failed\n"
    )
    _assert_old_keyring(db_url, before)

    _drop_hold(db_url)
    result = s2c1.rotate(monkeypatch, caplog, db_url, "2", sentinels=sentinels)
    assert result == (0, ROTATED, "")
    _assert_new_keyring(db_url)


# --- AAD: an envelope moved to another row ------------------------------------------


def test_envelopes_swapped_between_rows_are_refused(
    db_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s2c1.build_fixture(db_url)
    sentinels = s2c1.fixture_sentinels(db_url)
    (first_id, first), (second_id, second) = base.fetch(
        db_url,
        "SELECT id, secret_payload FROM connection"
        " WHERE secret_provider = 'local_aead' ORDER BY id LIMIT 2",
    )
    with psycopg.connect(db_url) as conn:
        for row_id, envelope in ((first_id, second), (second_id, first)):
            conn.execute(
                "UPDATE connection SET secret_payload = %s WHERE id = %s",
                (Jsonb(envelope), row_id),
            )
    before = s2c1.snapshot(db_url)
    # Intact envelopes: each opens under the AAD of the row it came from only.
    for row_id, origin_id, envelope in (
        (first_id, second_id, second),
        (second_id, first_id, first),
    ):
        assert secret_store.open(
            s2c1.CURRENT, "connection", int(origin_id), "secret_payload", envelope
        ) == {"password": s2c1.PASSWORD}
        with pytest.raises(secret_store.SecretsUnavailable):
            secret_store.open(
                s2c1.CURRENT, "connection", int(row_id), "secret_payload", envelope
            )

    result = s2c1.rotate(monkeypatch, caplog, db_url, "2", sentinels=sentinels)
    assert result == (1, "", OPEN_FAILED)
    assert s2c1.snapshot(db_url) == before


# --- File backup and restore --------------------------------------------------------


def _server_binary(url: str, name: str) -> str:
    """The server's own client binary; tests and server share the host."""
    [(bindir,)] = base.fetch(url, "SELECT setting FROM pg_config WHERE name = 'BINDIR'")
    path = shutil.which(name, path=bindir)
    if path is None:
        pytest.skip(f"{name} of the PostgreSQL server is not on this host")
    return path


def test_file_backup_restores_secrets_only_with_the_keyring(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    s2c1.build_fixture(db_url)
    original = s2c1.snapshot(db_url)
    sentinels = s2c1.fixture_sentinels(db_url)
    dump = tmp_path / "assist.dump"
    # Uncompressed custom format: the COPY data can be searched as bytes.
    subprocess.run(
        [
            _server_binary(db_url, "pg_dump"),
            "--format=custom",
            "--compress=0",
            f"--file={dump}",
            f"--dbname={db_url}",
        ],
        check=True,
        capture_output=True,
    )
    raw = dump.read_bytes()
    assert sentinels[0].encode() in raw  # the envelopes are in the file
    for secret in (SENTINEL_SECRET_KEY, s2c1.PASSWORD, s2c1.AUTH_TOKEN):
        assert secret.encode() not in raw

    with throwaway_database(require_postgres()) as restored:
        subprocess.run(
            [
                _server_binary(db_url, "pg_restore"),
                "--exit-on-error",
                "--no-owner",
                f"--dbname={restored}",
                str(dump),
            ],
            check=True,
            capture_output=True,
        )
        assert s2c1.snapshot(restored) == original

        # The file alone: a wrong key opens nothing and rotate changes nothing.
        wrong = secret_store.Keyring.from_encoded(s2c1.WRONG_KEY, 1)
        for table, row_id, column, envelope in s2c1.local_envelopes(restored):
            with pytest.raises(secret_store.SecretsUnavailable):
                secret_store.open(wrong, table, row_id, column, envelope)
        monkeypatch.setenv("SQLPLUS_SECRET_KEY", s2c1.WRONG_KEY)
        result = s2c1.rotate(monkeypatch, caplog, restored, "2", sentinels=sentinels)
        assert result == (1, "", OPEN_FAILED)
        assert s2c1.snapshot(restored) == original

        # The file and the keyring: every secret opens, rotation succeeds.
        monkeypatch.setenv("SQLPLUS_SECRET_KEY", SENTINEL_SECRET_KEY)
        _assert_old_keyring(restored, original)
        result = s2c1.rotate(monkeypatch, caplog, restored, "2", sentinels=sentinels)
        assert result == (0, ROTATED, "")
        _assert_new_keyring(restored)
    assert s2c1.snapshot(db_url) == original

"""ACL1: stored ACL preconditions, with real row-lock contention."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_run_s3b4 import _login, _user

from sqlplus.app import create_app

URL = "/api/v1/reports/acl1_report/acl"
CAPABILITIES = (
    "can_view",
    "can_view_pii",
    "can_export",
    "can_edit",
    "can_publish",
    "can_manage_acl",
)


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        upgrade_head()
        yield url


@pytest.fixture
def managers(db_url: str) -> Iterator[tuple[TestClient, dict, TestClient, dict]]:
    owner_id = _user(db_url, "acl1-owner", "author")
    manager_id = _user(db_url, "acl1-manager", "author")
    host, port = target_host_port()
    with psycopg.connect(db_url) as conn:
        connection = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload) VALUES ('acl1', %s, %s, "
            "'northwind', 'northwind_ro', 'env', %s) RETURNING id",
            (host, port, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW"})),
        ).fetchone()
        assert connection is not None, "fixture connection was created"
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, can_use) "
            "VALUES (%s, %s, true)",
            (connection[0], owner_id),
        )
    with (
        TestClient(create_app(), base_url="https://testserver") as owner,
        TestClient(create_app(), base_url="https://testserver") as manager,
    ):
        owner_headers = _login(owner, "acl1-owner")
        manager_headers = _login(manager, "acl1-manager")
        created = owner.post(
            "/api/v1/reports",
            headers=owner_headers,
            json={
                "connection_id": str(connection[0]),
                "slug": "acl1_report",
                "title": "ACL1 report",
                "folder": "ACL1",
            },
        )
        assert created.status_code == 201, f"fixture report: {created.text}"
        with psycopg.connect(db_url) as conn:
            conn.execute(
                "INSERT INTO report_acl (report_id, user_id, can_manage_acl) "
                "VALUES (%s, %s, true)",
                (int(created.json()["report_id"]), manager_id),
            )
        yield owner, owner_headers, manager, manager_headers


def _read(client: TestClient) -> dict:
    response = client.get(URL)
    assert response.status_code == 200, f"manager reads ACL: {response.text}"
    return response.json()


def _role(**rights: bool) -> dict:
    return {
        "role": "viewer",
        "user_id": None,
        **dict.fromkeys(CAPABILITIES, False),
        **rights,
    }


def _stored(db_url: str, report_id: str) -> list[dict]:
    with psycopg.connect(db_url) as conn:
        rows = conn.execute(
            "SELECT role, user_id, can_view, can_view_pii, can_export, "
            "can_edit, can_publish, can_manage_acl FROM report_acl "
            "WHERE report_id = %s ORDER BY role NULLS LAST, user_id",
            (int(report_id),),
        ).fetchall()
    return [
        {
            "role": row[0],
            "user_id": None if row[1] is None else str(row[1]),
            **dict(zip(CAPABILITIES, row[2:], strict=True)),
        }
        for row in rows
    ]


def _lock_waiters(db_url: str, wanted: int, finished) -> int:
    """PUTs waiting on the held report row: polls until `wanted` or one ended."""
    waiting = 0
    deadline = time.monotonic() + 30
    with psycopg.connect(db_url, autocommit=True) as observer:
        while time.monotonic() < deadline:
            waiting = observer.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND query LIKE "
                "'SELECT id FROM report WHERE id = %FOR UPDATE'"
            ).fetchone()[0]
            if waiting == wanted or finished():
                break
            time.sleep(0.05)
    return waiting


def _changed(response) -> None:
    assert response.status_code == 409, f"stale ACL refuses with 409: {response.text}"
    assert response.json()["error_class"] == "conflict", "stale ACL has conflict class"
    assert response.json()["details"]["message_key"] == "acl.changed", (
        "stale ACL has its own key"
    )


def test_matching_reordered_and_put_response_preconditions(db_url, managers) -> None:
    owner, headers, _, _ = managers
    loaded = _read(owner)
    replacement = [_role(can_export=True), *loaded["entries"]]
    expected_body = {"report_id": loaded["report_id"], "entries": replacement}
    expected = loaded["entries"]
    for reorder in (False, True, False):
        response = owner.put(
            URL,
            headers=headers,
            json={
                "entries": replacement,
                "expected_entries": list(reversed(expected)) if reorder else expected,
            },
        )
        assert response.status_code == 200, (
            f"matching precondition accepted: {response.text}"
        )
        assert response.json() == expected_body, (
            "PUT retains the exact two-field response"
        )
        expected = response.json()["entries"]
    assert _read(owner) == expected_body, "GET retains the exact two-field response"
    assert _stored(db_url, loaded["report_id"]) == replacement, (
        "accepted ACL was stored"
    )


@pytest.mark.parametrize(
    "same_body", [False, True], ids=["different-body", "current-body"]
)
def test_stale_precondition_preserves_other_manager(
    db_url, managers, same_body
) -> None:
    owner, headers, manager, other_headers = managers
    loaded = _read(owner)
    other = [_role(can_export=True), *loaded["entries"]]
    changed = manager.put(URL, headers=other_headers, json={"entries": other})
    assert changed.status_code == 200, f"other manager replaces ACL: {changed.text}"
    response = owner.put(
        URL,
        headers=headers,
        json={
            "entries": other if same_body else loaded["entries"],
            "expected_entries": loaded["entries"],
        },
    )
    _changed(response)
    assert _stored(db_url, loaded["report_id"]) == other, (
        "stale save preserves rival rows"
    )


@pytest.mark.parametrize("revoked", [*CAPABILITIES, "principal"])
def test_stale_precondition_does_not_restore_revoked(db_url, managers, revoked) -> None:
    owner, headers, manager, other_headers = managers
    first = _read(owner)
    granted = _role(**dict.fromkeys(CAPABILITIES, True))
    seeded = owner.put(
        URL, headers=headers, json={"entries": [granted, *first["entries"]]}
    )
    assert seeded.status_code == 200, f"fixture grant accepted: {seeded.text}"
    loaded = seeded.json()["entries"]
    rival = (
        first["entries"]
        if revoked == "principal"
        else [dict(granted, **{revoked: False}), *first["entries"]]
    )
    changed = manager.put(URL, headers=other_headers, json={"entries": rival})
    assert changed.status_code == 200, f"rival revokes {revoked}: {changed.text}"
    response = owner.put(
        URL, headers=headers, json={"entries": loaded, "expected_entries": loaded}
    )
    _changed(response)
    assert _stored(db_url, first["report_id"]) == rival, (
        f"revoked {revoked} stays revoked"
    )


@pytest.mark.parametrize(
    "malformed",
    ["null", "string", "both", "missing-boolean", "duplicate", "non-boolean"],
)
def test_malformed_precondition_is_invalid_and_does_not_write(
    db_url, managers, malformed
) -> None:
    owner, headers, _, _ = managers
    loaded = _read(owner)
    entry = loaded["entries"][0]
    expected = {
        "null": None,
        "string": "not a list",
        "both": [dict(entry, role="author")],
        "missing-boolean": [{k: v for k, v in entry.items() if k != "can_export"}],
        "duplicate": [entry, entry],
        "non-boolean": [dict(entry, can_export=1)],
    }[malformed]
    response = owner.put(
        URL,
        headers=headers,
        json={
            "entries": [_role(can_export=True), *loaded["entries"]],
            "expected_entries": expected,
        },
    )
    assert response.status_code == 400, (
        f"malformed {malformed} rejected: {response.text}"
    )
    assert response.json()["error_class"] == "invalid_request", (
        "malformed precondition class"
    )
    assert _stored(db_url, loaded["report_id"]) == loaded["entries"], (
        "invalid body preserves rows"
    )


def test_concurrent_preconditions_have_one_winner(db_url, managers) -> None:
    owner, headers, manager, other_headers = managers
    loaded = _read(owner)
    bodies = [
        [_role(can_export=True), *loaded["entries"]],
        [_role(can_view_pii=True), *loaded["entries"]],
    ]
    results = {}
    errors = []

    def put(index, client, csrf):
        try:
            results[index] = client.put(
                URL,
                headers=csrf,
                json={"entries": bodies[index], "expected_entries": loaded["entries"]},
            )
        except Exception as exc:
            errors.append(exc)

    workers = [
        threading.Thread(target=put, args=(0, owner, headers)),
        threading.Thread(target=put, args=(1, manager, other_headers)),
    ]
    with psycopg.connect(db_url) as holder:
        holder.execute(
            "SELECT id FROM report WHERE id = %s FOR UPDATE",
            (int(loaded["report_id"]),),
        )
        for worker in workers:
            worker.start()
        try:
            waiting = _lock_waiters(db_url, 2, lambda: results or errors)
            assert waiting == 2, (
                f"both PUTs must wait on held report lock; saw {waiting}, results={results}, errors={errors}"
            )
        finally:
            holder.commit()
            for worker in workers:
                worker.join(timeout=30)
    assert all(not worker.is_alive() for worker in workers), "both PUT threads finished"
    assert not errors, f"PUT threads had no exceptions: {errors}"
    assert sorted(r.status_code for r in results.values()) == [200, 409], (
        "exactly one save wins"
    )
    winner = next(i for i, r in results.items() if r.status_code == 200)
    _changed(results[1 - winner])
    assert _stored(db_url, loaded["report_id"]) == bodies[winner], (
        "stored ACL is exactly the winner"
    )


@pytest.mark.parametrize("revoked", [False, True], ids=["control", "revoked"])
def test_right_revoked_during_lock_wait_is_denied_not_stale(
    db_url, managers, revoked
) -> None:
    owner, _, manager, headers = managers
    loaded = _read(owner)
    report_id = int(loaded["report_id"])
    after = loaded["entries"]
    results = {}
    errors = []

    def put():
        try:
            results[0] = manager.put(
                URL,
                headers=headers,
                json={
                    "entries": loaded["entries"],
                    "expected_entries": loaded["entries"],
                },
            )
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=put)
    with psycopg.connect(db_url) as holder:
        holder.execute("SELECT id FROM report WHERE id = %s FOR UPDATE", (report_id,))
        worker.start()
        try:
            waiting = _lock_waiters(db_url, 1, lambda: results or errors)
            assert waiting == 1, (
                f"PUT must pass the guard and wait on held report lock; saw {waiting}, results={results}, errors={errors}"
            )
            if revoked:
                with psycopg.connect(db_url) as conn:
                    row = conn.execute(
                        "UPDATE report_acl SET can_manage_acl = false "
                        "WHERE report_id = %s AND user_id = (SELECT id FROM app_user "
                        "WHERE login = 'acl1-manager') RETURNING user_id",
                        (report_id,),
                    ).fetchone()
                assert row is not None, "manager row lost its right"
                after = [
                    dict(entry, can_manage_acl=False)
                    if entry["user_id"] == str(row[0])
                    else entry
                    for entry in loaded["entries"]
                ]
        finally:
            holder.commit()
            worker.join(timeout=30)
    assert not worker.is_alive(), "PUT thread finished"
    assert not errors, f"PUT thread had no exceptions: {errors}"
    response = results[0]
    if revoked:
        assert response.status_code == 403, (
            f"revoked manager is denied, not told of a change: {response.text}"
        )
        assert response.json()["error_class"] == "denied", "revoked manager class"
    else:
        assert response.status_code == 200, (
            f"same PUT with the right kept is accepted: {response.text}"
        )
    assert _stored(db_url, loaded["report_id"]) == after, (
        "rows are exactly the state before the PUT was released"
    )


@pytest.mark.parametrize("body", ["last-manager", "unknown-user", "unknown-expected"])
def test_stale_precondition_precedes_replacement_checks(db_url, managers, body) -> None:
    owner, headers, manager, other_headers = managers
    loaded = _read(owner)
    other = [_role(can_export=True), *loaded["entries"]]
    changed = manager.put(URL, headers=other_headers, json={"entries": other})
    assert changed.status_code == 200, f"rival ACL change accepted: {changed.text}"
    entries = [] if body == "last-manager" else other
    expected = loaded["entries"]
    if body == "unknown-user":
        entries = [*other, dict(_role(), role=None, user_id="9223372036854775807")]
    if body == "unknown-expected":
        expected = [dict(_role(), role=None, user_id="9223372036854775807")]
    response = owner.put(
        URL, headers=headers, json={"entries": entries, "expected_entries": expected}
    )
    _changed(response)
    assert _stored(db_url, loaded["report_id"]) == other, (
        "precondition refusal preserves rival rows"
    )


def test_legacy_unconditional_replacement_after_rival_change(db_url, managers) -> None:
    owner, headers, manager, other_headers = managers
    loaded = _read(owner)
    for client, csrf, entries in (
        (owner, headers, [_role(can_export=True), *loaded["entries"]]),
        (manager, other_headers, [_role(can_view_pii=True), *loaded["entries"]]),
        (owner, headers, loaded["entries"]),
    ):
        response = client.put(URL, headers=csrf, json={"entries": entries})
        assert response.status_code == 200, (
            f"legacy unconditional replacement accepted: {response.text}"
        )
    assert _stored(db_url, loaded["report_id"]) == loaded["entries"], (
        "legacy client replaced rival change"
    )


def test_other_report_acl_does_not_invalidate_precondition(db_url, managers) -> None:
    owner, headers, _, _ = managers
    loaded = _read(owner)
    draft = owner.get("/api/v1/reports/acl1_report/draft")
    assert draft.status_code == 200, "fixture draft gives connection id"
    created = owner.post(
        "/api/v1/reports",
        headers=headers,
        json={
            "connection_id": draft.json()["connection_id"],
            "slug": "acl1_other",
            "title": "Other ACL1 report",
            "folder": "ACL1",
        },
    )
    assert created.status_code == 201, f"other report created: {created.text}"
    other_url = "/api/v1/reports/acl1_other/acl"
    other = owner.get(other_url)
    assert other.status_code == 200, "other report ACL loaded"
    changed = owner.put(
        other_url,
        headers=headers,
        json={"entries": [_role(can_export=True), *other.json()["entries"]]},
    )
    assert changed.status_code == 200, "other report ACL changed"
    response = owner.put(
        URL,
        headers=headers,
        json={"entries": loaded["entries"], "expected_entries": loaded["entries"]},
    )
    assert response.status_code == 200, (
        f"other report cannot cause false conflict: {response.text}"
    )
    assert _stored(db_url, loaded["report_id"]) == loaded["entries"], (
        "target report unchanged"
    )


def test_fresh_precondition_after_rival_change(db_url, managers) -> None:
    owner, headers, manager, other_headers = managers
    loaded = _read(owner)
    changed = manager.put(
        URL,
        headers=other_headers,
        json={"entries": [_role(can_export=True), *loaded["entries"]]},
    )
    assert changed.status_code == 200, "other manager changed ACL"
    fresh = _read(owner)
    response = owner.put(
        URL,
        headers=headers,
        json={"entries": loaded["entries"], "expected_entries": fresh["entries"]},
    )
    assert response.status_code == 200, f"fresh rival state accepted: {response.text}"
    assert _stored(db_url, loaded["report_id"]) == loaded["entries"], (
        "fresh precondition allows replacement"
    )


def test_user_metadata_does_not_invalidate_precondition(db_url, managers) -> None:
    owner, headers, _, _ = managers
    loaded = _read(owner)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE app_user SET display_name = 'Renamed', is_active = false WHERE login = 'acl1-manager'"
        )
    response = owner.put(
        URL,
        headers=headers,
        json={"entries": loaded["entries"], "expected_entries": loaded["entries"]},
    )
    assert response.status_code == 200, (
        f"user metadata cannot cause false conflict: {response.text}"
    )
    assert _stored(db_url, loaded["report_id"]) == loaded["entries"], (
        "only ACL rights compared"
    )

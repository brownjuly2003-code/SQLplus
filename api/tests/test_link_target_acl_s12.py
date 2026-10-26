"""Review 2026-10-24, finding 6: a link names only a report its author sees.

The author of a link sees its target as GET report does: with can_edit, or
with can_view once it is published. PUT draft refuses a new target it does
not see with the 400 of an unknown id; seal refuses such a target with the
409 of an unknown or stale one, before its parameter names are compared;
the 409 of publish names only reports the publisher sees.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_authoring_s4a_create import _put_body
from test_authoring_s4b_publish import _insert_revision
from test_authoring_s4b_seal import _ready_draft
from test_preview_s4a import _draft
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.jcs import sha256_hex

TARGET_HASH = sha256_hex(
    {"parameters": [{"name": "id", "pg_type": "integer", "required": True}]}
)
OTHER_HASH = sha256_hex(
    {"parameters": [{"name": "other", "pg_type": "integer", "required": True}]}
)
UNKNOWN_ID = "9223372036854775807"


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S4A_PREVIEW", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url="https://testserver", raise_server_exceptions=False
    ) as value:
        yield value


def _published(db_url: str, source_id: int, slug: str, param_hash: str) -> int:
    """A published report beside `source_id`, with no ACL row for anyone."""
    with psycopg.connect(db_url) as conn:
        row = conn.execute(
            "INSERT INTO report (connection_id, slug, title, owner_id) "
            "SELECT connection_id, %s, 'Target', owner_id FROM report "
            "WHERE id = %s RETURNING id, owner_id",
            (slug, source_id),
        ).fetchone()
        assert row is not None
        report_id, owner_id = int(row[0]), int(row[1])
        revision_id = _insert_revision(
            conn, report_id, 1, owner_id, "SELECT :id::integer AS id", param_hash
        )
        conn.execute(
            "INSERT INTO revision_parameter (revision_id, name, pg_type, ui_type, "
            "required, position) VALUES (%s, 'id', 'integer', 'number', true, 0)",
            (revision_id,),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (revision_id, report_id),
        )
    return report_id


def _grant(db_url: str, report_id: int, user_id: int, **rights: bool) -> None:
    names = ", ".join(rights)
    with psycopg.connect(db_url) as conn:
        conn.execute(
            f"INSERT INTO report_acl (report_id, user_id, {names}) "
            f"VALUES (%s, %s{', %s' * len(rights)})",
            (report_id, user_id, *rights.values()),
        )


def _revoke(db_url: str, report_id: int, user_id: int) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "DELETE FROM report_acl WHERE report_id = %s AND user_id = %s",
            (report_id, user_id),
        )


def _link(target_id: object, mapping: dict[str, str] | None = None, **change: Any):
    return {
        "trigger_column": "id",
        "target_report_id": str(target_id),
        "target_param_contract_hash": TARGET_HASH,
        "mapping": mapping or {"id": "id"},
        "label": "Open target",
        "mode": "navigate",
        **change,
    }


def _body(draft: dict[str, Any], links: list[dict[str, Any]]) -> dict[str, Any]:
    body = _put_body(draft)
    body["columns"] = [
        dict(column, is_link_trigger=True) if column["name"] == "id" else column
        for column in draft["columns"]
    ]
    body["links"] = links
    return body


def _same(left: Any, right: Any) -> None:
    assert {**left.json(), "trace_id": None} == {**right.json(), "trace_id": None}


DRAFT = "/api/v1/reports/preview_report/draft"
SEAL = "/api/v1/reports/preview_report/seal"


def test_put_draft_takes_a_new_target_only_if_the_author_sees_it(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    source_id = int(draft["report_id"])
    author_id = int(draft["updated_by"])
    hidden = _published(db_url, source_id, "hidden_target", TARGET_HASH)
    seen = _published(db_url, source_id, "seen_target", TARGET_HASH)
    edited = _published(db_url, source_id, "edited_target", TARGET_HASH)
    _grant(db_url, seen, author_id, can_view=True)
    _grant(db_url, edited, author_id, can_edit=True)

    unknown = client.put(DRAFT, json=_body(draft, [_link(UNKNOWN_ID)]), headers=headers)
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["error_class"] == "invalid_request"
    not_seen = client.put(DRAFT, json=_body(draft, [_link(hidden)]), headers=headers)
    assert not_seen.status_code == 400, not_seen.text
    _same(not_seen, unknown)
    with psycopg.connect(db_url) as conn:
        # can_view on an unpublished report is not seeing it either.
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s", (seen,)
        )
    unpublished = client.put(DRAFT, json=_body(draft, [_link(seen)]), headers=headers)
    assert unpublished.status_code == 400, unpublished.text
    _same(unpublished, unknown)
    assert client.get(DRAFT).json()["version"] == draft["version"]

    # can_edit sees a target in any state.
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s", (edited,)
        )
    saved = client.put(DRAFT, json=_body(draft, [_link(edited)]), headers=headers)
    assert saved.status_code == 200, saved.text
    assert [item["target_report_id"] for item in saved.json()["links"]] == [str(edited)]

    # A target already in the draft stays after the right to it is lost.
    _revoke(db_url, edited, author_id)
    kept = client.put(
        DRAFT,
        json=_body(saved.json(), [_link(edited, label="Renamed")]),
        headers=headers,
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["links"][0]["label"] == "Renamed"
    # Beside it, a new target is still checked.
    added = client.put(
        DRAFT,
        json=_body(kept.json(), [_link(edited), _link(hidden, label="Other")]),
        headers=headers,
    )
    assert added.status_code == 400, added.text
    _same(added, unknown)


def test_seal_refuses_a_target_the_author_does_not_see_as_a_stale_one(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _ready_draft(db_url, client)
    source_id = int(draft["report_id"])
    author_id = int(draft["updated_by"])
    target = _published(db_url, source_id, "seal_target", TARGET_HASH)
    _grant(db_url, target, author_id, can_view=True)

    def seal(current: dict[str, Any], key: str) -> Any:
        return client.post(
            SEAL,
            json={"version": current["version"]},
            headers=dict(headers, **{"Idempotency-Key": key}),
        )

    stale = client.put(
        DRAFT,
        json=_body(draft, [_link(target, target_param_contract_hash=OTHER_HASH)]),
        headers=headers,
    )
    assert stale.status_code == 200, stale.text
    stale_seal = seal(stale.json(), "seal-stale")
    assert stale_seal.status_code == 409, stale_seal.text
    assert stale_seal.json()["error_class"] == "conflict"

    # A seen target answers a wrong parameter name with 400 ...
    wrong = client.put(
        DRAFT,
        json=_body(stale.json(), [_link(target, {"unknown": "id"})]),
        headers=headers,
    )
    assert wrong.status_code == 200, wrong.text
    wrong_seal = seal(wrong.json(), "seal-wrong-name")
    assert wrong_seal.status_code == 400, wrong_seal.text
    # ... a target the author no longer sees tells nothing of its parameters.
    _revoke(db_url, target, author_id)
    hidden_seal = seal(wrong.json(), "seal-hidden-wrong-name")
    assert hidden_seal.status_code == 409, hidden_seal.text
    _same(hidden_seal, stale_seal)
    valid = client.put(
        DRAFT, json=_body(wrong.json(), [_link(target)]), headers=headers
    )
    assert valid.status_code == 200, valid.text
    hidden_valid = seal(valid.json(), "seal-hidden-valid")
    assert hidden_valid.status_code == 409, hidden_valid.text
    _same(hidden_valid, stale_seal)
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT count(*) FROM report_revision WHERE report_id = %s", (source_id,)
        ).fetchone() == (0,)

    # The control: the same draft seals once the author sees the target again.
    _grant(db_url, target, author_id, can_view=True)
    sealed = seal(valid.json(), "seal-seen-valid")
    assert sealed.status_code == 201, sealed.text


def test_publish_conflict_names_only_reports_the_publisher_sees(
    db_url: str, client: TestClient
) -> None:
    draft, headers = _draft(db_url, client, "SELECT 1::integer AS id")
    target_id = int(draft["report_id"])
    owner_id = int(draft["updated_by"])
    with psycopg.connect(db_url) as conn:
        target_r1 = _insert_revision(
            conn, target_id, 1, owner_id, "SELECT :id::integer AS id", TARGET_HASH
        )
        target_r2 = _insert_revision(
            conn, target_id, 2, owner_id, "SELECT :other::integer AS id", OTHER_HASH
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (target_r1, target_id),
        )
    sources = []
    for slug in ("hidden_source", "seen_source"):
        source_id = _published(db_url, target_id, slug, sha256_hex({"parameters": []}))
        with psycopg.connect(db_url) as conn:
            conn.execute(
                "INSERT INTO revision_link (revision_id, trigger_column, "
                "target_report_id, target_param_contract_hash, mapping, label) "
                "SELECT published_revision_id, 'id', %s, %s, %s, 'Open target' "
                "FROM report WHERE id = %s",
                (target_id, TARGET_HASH, Jsonb({"id": "id"}), source_id),
            )
        sources.append(source_id)
    _grant(db_url, sources[1], owner_id, can_view=True)

    def publish(key: str) -> Any:
        return client.post(
            "/api/v1/reports/preview_report/publish",
            json={"revision_id": str(target_r2)},
            headers=dict(headers, **{"Idempotency-Key": key}),
        )

    conflict = publish("publish-one-hidden")
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["details"] == {
        "message_key": "publication.incompatible_contract",
        "links": [{"report_slug": "seen_source", "trigger_column": "id"}],
    }
    # A source the publisher does not see still blocks the publication.
    _revoke(db_url, sources[1], owner_id)
    hidden = publish("publish-all-hidden")
    assert hidden.status_code == 409, hidden.text
    assert hidden.json()["details"] == {
        "message_key": "publication.incompatible_contract",
        "links": [],
    }
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT published_revision_id FROM report WHERE id = %s", (target_id,)
        ).fetchone() == (target_r1,)
        assert conn.execute(
            "SELECT count(*) FROM publication_event WHERE report_id = %s", (target_id,)
        ).fetchone() == (0,)

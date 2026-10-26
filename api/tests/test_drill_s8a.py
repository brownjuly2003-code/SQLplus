"""S8a: row link descriptors and POST drill over immutable revision links."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

import psycopg
import pytest
from fastapi.testclient import TestClient
from pgutil import require_postgres, target_host_port, throwaway_database, upgrade_head
from psycopg.types.json import Jsonb
from test_targets_s2c2 import _northwind_password

from sqlplus.app import create_app
from sqlplus.execution.stream import RowLink, _bind_links
from sqlplus.execution.target import ResultColumn, describe_query
from sqlplus.passwords import Passwords
from sqlplus.sqlcheck import validate_sql

PASSWORD = "s8a-test-password"
BASE_URL = "https://testserver"
HASH_A = "a" * 64
HASH_B = "b" * 64
SOURCE_SQL = (
    "SELECT id::integer AS id, category_id::integer AS category_id, "
    "name::text AS name, note::text AS note FROM (VALUES "
    "(1, 10, 'alpha', 'first'), (2, NULL, 'beta', 'second'), "
    "(3, 30, 'gamma', NULL)) AS t(id, category_id, name, note)"
)
TARGET_SQL = (
    "SELECT n::integer AS id, coalesce(:label, 'none')::text AS label "
    "FROM generate_series(:category, :category + 2) AS n"
)
# name, pg_type, required, default_value
TARGET_PARAMETERS = (
    ("category", "integer", True, None),
    ("label", "text", False, None),
)
TARGET_SAMPLES = {"category": 1, "label": "x"}
GUARDED_SQL = (
    "SELECT 1::integer AS id, 10::integer AS category_id, 'alpha'::text AS name, "
    "'private'::text AS note, 'inner'::text AS internal"
)


@dataclass(frozen=True)
class _Report:
    slug: str
    report_id: int
    revision_id: int
    connection_id: int


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with throwaway_database(require_postgres()) as url:
        monkeypatch.setenv("SQLPLUS_DATABASE_URL", url)
        monkeypatch.setenv("SQLPLUS_TARGET_PASSWORD_S8A", _northwind_password())
        upgrade_head()
        yield url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    with TestClient(
        create_app(), base_url=BASE_URL, raise_server_exceptions=False
    ) as value:
        yield value


def _user(url: str, login: str, role: str = "viewer") -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (login, login, role, Passwords().hash(PASSWORD)),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _login(client: TestClient, login: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"login": login, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _records(response) -> list[dict[str, object]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/x-ndjson; charset=utf-8"
    return [json.loads(line) for line in response.content.splitlines()]


def _seed(
    url: str,
    *,
    owner_id: int,
    slug: str,
    sql_text: str,
    parameters: Sequence[tuple[str, str, bool, object]] = (),
    samples: Mapping[str, object] | None = None,
    contract_hash: str = HASH_A,
    viewers: Sequence[int] = (),
    pii_viewers: Sequence[int] = (),
    roles: Sequence[str] = (),
    sensitivity: Mapping[str, str] | None = None,
    hidden: Sequence[str] = (),
    budget: Mapping[str, object] | None = None,
    published: bool = True,
    base: _Report | None = None,
) -> _Report:
    """One report with one sealed revision; `base` adds the next revision to it."""
    host, port = target_host_port()
    tokenized = validate_sql(sql_text, {item[0]: item[1] for item in parameters})
    with psycopg.connect(
        f"postgresql://northwind_ro@{host}:{port}/northwind",
        password=_northwind_password(),
    ) as target:
        descriptor = describe_query(target, tokenized.bind_sql, dict(samples or {}))
    assert descriptor.columns[0].name == "id"
    with psycopg.connect(url) as conn:
        if base is None:
            connection_row = conn.execute(
                "INSERT INTO connection (name, host, port, dbname, username, "
                "secret_provider, secret_payload, max_concurrency) "
                "VALUES (%s, %s, %s, 'northwind', 'northwind_ro', 'env', "
                "%s, 1) RETURNING id",
                (slug, host, port, Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_S8A"})),
            ).fetchone()
            assert connection_row is not None
            connection_id = int(connection_row[0])
            report_row = conn.execute(
                "INSERT INTO report (connection_id, slug, title, owner_id) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (connection_id, slug, slug, owner_id),
            ).fetchone()
            assert report_row is not None
            report_id = int(report_row[0])
            revision_no = 1
        else:
            connection_id, report_id = base.connection_id, base.report_id
            number = conn.execute(
                "SELECT max(revision_no) FROM report_revision WHERE report_id = %s",
                (report_id,),
            ).fetchone()
            assert number is not None
            revision_no = int(number[0]) + 1
        revision_row = conn.execute(
            "INSERT INTO report_revision (report_id, revision_no, seal_idempotency_key, "
            "source_draft_version, sql_text, sql_hash, bind_sql, visualization, "
            "sort_contract, budget, export_budget, export_allowed, "
            "param_contract_hash, schema_fingerprint, sealed_by) "
            "VALUES (%s, %s, %s, 1, %s, %s, %s, 'table', %s, %s, %s, false, "
            "%s, %s, %s) RETURNING id",
            (
                report_id,
                revision_no,
                f"{slug}-{revision_no}",
                sql_text,
                hashlib.sha256(sql_text.encode()).hexdigest(),
                tokenized.bind_sql,
                Jsonb(
                    [
                        {
                            "column": "id",
                            "direction": "asc",
                            "nulls": "last",
                            "tie_breaker": True,
                        }
                    ]
                ),
                Jsonb(dict(budget or {})),
                Jsonb({}),
                contract_hash,
                descriptor.fingerprint,
                owner_id,
            ),
        ).fetchone()
        assert revision_row is not None
        revision_id = int(revision_row[0])
        for position, column in enumerate(descriptor.columns):
            level = (sensitivity or {}).get(column.name, "none")
            visible = column.name not in hidden
            conn.execute(
                "INSERT INTO revision_column (revision_id, name, pg_type, label, "
                "format, visible, sortable, is_key, is_link_trigger, sensitivity, "
                "position) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    revision_id,
                    column.name,
                    column.pg_type,
                    f"Label {column.name}",
                    Jsonb({"kind": "plain"}),
                    visible,
                    position == 0,
                    position == 0,
                    visible and level == "none",
                    level,
                    position,
                ),
            )
        for position, (name, pg_type, required, default) in enumerate(parameters):
            conn.execute(
                "INSERT INTO revision_parameter (revision_id, name, pg_type, "
                "ui_type, required, default_value, position) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    revision_id,
                    name,
                    pg_type,
                    "text" if pg_type == "text" else "number",
                    required,
                    None if default is None else Jsonb(default),
                    position,
                ),
            )
        if base is None:
            for user_id in dict.fromkeys([*viewers, *pii_viewers]):
                conn.execute(
                    "INSERT INTO report_acl (report_id, user_id, can_view, "
                    "can_view_pii) VALUES (%s, %s, true, %s)",
                    (report_id, user_id, user_id in pii_viewers),
                )
            for role in roles:
                conn.execute(
                    "INSERT INTO report_acl (report_id, role, can_view) "
                    "VALUES (%s, %s, true)",
                    (report_id, role),
                )
        if published:
            conn.execute(
                "UPDATE report SET published_revision_id = %s WHERE id = %s",
                (revision_id, report_id),
            )
    return _Report(slug, report_id, revision_id, connection_id)


def _target(url: str, owner_id: int, slug: str = "s8a-target", **options) -> _Report:
    return _seed(
        url,
        owner_id=owner_id,
        slug=slug,
        sql_text=TARGET_SQL,
        parameters=options.pop("parameters", TARGET_PARAMETERS),
        samples=TARGET_SAMPLES,
        **options,
    )


def _link(
    url: str,
    source: _Report,
    trigger: str,
    target: _Report,
    mapping: Mapping[str, str],
    label: str,
    contract_hash: str = HASH_A,
) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO revision_link (revision_id, trigger_column, "
            "target_report_id, target_param_contract_hash, mapping, label) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (
                source.revision_id,
                trigger,
                target.report_id,
                contract_hash,
                Jsonb(dict(mapping)),
                label,
            ),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _descriptor(
    link_id: int, trigger: str, label: str, target: _Report, params: dict[str, object]
) -> dict[str, object]:
    return {
        "revision_link_id": str(link_id),
        "trigger_column": trigger,
        "label": label,
        "target_slug": target.slug,
        "params": params,
    }


def _run(client: TestClient, headers: dict[str, str], slug: str):
    return client.post(
        f"/api/v1/reports/{slug}/run", json={"parameters": {}}, headers=headers
    )


def _rows(response) -> list[dict[str, object]]:
    records = _records(response)
    assert records[0]["type"] == "header" and records[-1]["type"] == "trailer"
    return records[1:-1]


def _body(source: _Report, link_id: int, values: object, **extra) -> dict[str, object]:
    return {
        "source_revision_id": str(source.revision_id),
        "link_id": str(link_id),
        "values": values,
        **extra,
    }


def _drill(
    client: TestClient,
    headers: dict[str, str],
    source: _Report,
    link_id: int,
    values: object,
    **extra,
):
    return client.post(
        f"/api/v1/reports/{source.slug}/drill",
        json=_body(source, link_id, values, **extra),
        headers=headers,
    )


def _runs(url: str) -> list[tuple[str, str, int, str | None]]:
    with psycopg.connect(url) as conn:
        return conn.execute(
            "SELECT kind, status, revision_id, error_class FROM run ORDER BY started_at"
        ).fetchall()


def _denied(response) -> dict[str, object]:
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error_class"] == "denied"
    body.pop("trace_id")
    return body


def _invalid(response) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["error_class"] == "invalid_request"


def test_view_rows_carry_descriptors_of_the_allowed_links(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    by_category = _link(
        db_url, source, "category_id", target, {"category": "category_id"}, "Категория"
    )
    by_name = _link(
        db_url, source, "name", target, {"category": "id", "label": "note"}, "Имя"
    )
    rows = _rows(_run(client, _login(client, "s8a-viewer"), "s8a-source"))
    assert [row["values"] for row in rows] == [
        [1, 10, "alpha", "first"],
        [2, None, "beta", "second"],
        [3, 30, "gamma", None],
    ]

    def category(value: int) -> dict[str, object]:
        return _descriptor(
            by_category, "category_id", "Категория", target, {"category": value}
        )

    def name(ident: int, note: str | None) -> dict[str, object]:
        return _descriptor(
            by_name, "name", "Имя", target, {"category": ident, "label": note}
        )

    assert [row["links"] for row in rows] == [
        [category(10), name(1, "first")],
        # A NULL trigger makes no link; the other link of the row stays.
        [name(2, "second")],
        # A NULL mapping source that is not the trigger is passed as NULL.
        [category(30), name(3, None)],
    ]
    assert [row["truncated_cells"] for row in rows] == [[], [], []]


def test_links_follow_target_publication_contract_and_acl_of_the_principal(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    by_user = _target(db_url, owner, "s8a-by-user", viewers=[viewer])
    by_role = _target(db_url, owner, "s8a-by-role", roles=["viewer"])
    no_acl = _target(db_url, owner, "s8a-no-acl")
    author_only = _target(db_url, owner, "s8a-author-only", roles=["author"])
    stale = _target(db_url, owner, "s8a-stale", viewers=[viewer], contract_hash=HASH_B)
    retired = _target(db_url, owner, "s8a-retired", viewers=[viewer], published=False)
    source = _seed(
        db_url,
        owner_id=owner,
        slug="s8a-source",
        sql_text="SELECT 1::integer AS id, 10::integer AS category_id",
        viewers=[viewer],
    )
    for target in (by_user, by_role, no_acl, author_only, stale, retired):
        _link(
            db_url, source, "category_id", target, {"category": "category_id"}, "Цель"
        )
    headers = _login(client, "s8a-viewer")

    def offered() -> list[str]:
        (row,) = _rows(_run(client, headers, "s8a-source"))
        assert all(link["params"] == {"category": 10} for link in row["links"])
        assert [link["revision_link_id"] for link in row["links"]] == sorted(
            (link["revision_link_id"] for link in row["links"]), key=int
        )
        return [link["target_slug"] for link in row["links"]]

    assert offered() == ["s8a-by-user", "s8a-by-role"]
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "INSERT INTO report_acl (report_id, user_id, can_view) VALUES (%s, %s, true)",
            (no_acl.report_id, viewer),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = %s WHERE id = %s",
            (retired.revision_id, retired.report_id),
        )
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s",
            (by_user.report_id,),
        )
    assert offered() == ["s8a-by-role", "s8a-no-acl", "s8a-retired"]


def test_clipped_trigger_or_mapping_source_drops_only_that_link(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    long_text = "x" * 60
    source = _seed(
        db_url,
        owner_id=owner,
        slug="s8a-source",
        sql_text=(
            "SELECT 1::integer AS id, 7::integer AS category_id, "
            f"'{long_text}'::text AS name"
        ),
        viewers=[viewer],
        budget={"cell_cap": 32},
    )
    kept = _link(
        db_url, source, "category_id", target, {"category": "category_id"}, "Целая"
    )
    _link(db_url, source, "name", target, {"category": "id"}, "Обрезан триггер")
    _link(
        db_url,
        source,
        "category_id",
        target,
        {"category": "category_id", "label": "name"},
        "Обрезан источник",
    )
    (row,) = _rows(_run(client, _login(client, "s8a-viewer"), "s8a-source"))
    assert row["truncated_cells"] == [2]
    assert row["values"][2] != long_text
    assert row["links"] == [
        _descriptor(kept, "category_id", "Целая", target, {"category": 7})
    ]


def test_drill_runs_the_target_with_the_mapped_row_values(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    leaf = _target(db_url, owner, "s8a-leaf", viewers=[viewer])
    target = _target(db_url, owner, viewers=[viewer])
    onward = _link(db_url, target, "id", leaf, {"category": "id"}, "Дальше")
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    link = _link(
        db_url, source, "name", target, {"category": "id", "label": "note"}, "Имя"
    )
    headers = _login(client, "s8a-viewer")
    response = _drill(
        client,
        headers,
        source,
        link,
        {"id": 1, "category_id": 10, "name": "alpha", "note": "first"},
    )
    records = _records(response)
    assert [record["type"] for record in records] == [
        "header",
        "row",
        "row",
        "row",
        "trailer",
    ]
    assert [column["name"] for column in records[0]["columns"]] == ["id", "label"]
    assert records[0]["page"] == {"offset": 0, "size": 100}
    assert [row["values"] for row in records[1:4]] == [
        [1, "first"],
        [2, "first"],
        [3, "first"],
    ]
    # The rows are rows of the target: they carry its own links for the next hop.
    assert [row["links"] for row in records[1:4]] == [
        [_descriptor(onward, "id", "Дальше", leaf, {"category": ident})]
        for ident in (1, 2, 3)
    ]
    assert records[4]["completeness"] == "complete"
    assert records[4]["stats"]["row_count"] == 3
    status = client.get(f"/api/v1/runs/{records[0]['trace_id']}")
    assert status.status_code == 200, status.text
    assert status.json()["kind"] == "drill"
    assert status.json()["status"] == "succeeded"
    assert status.json()["revision_id"] == str(target.revision_id)
    assert status.json()["connection_id"] == str(target.connection_id)
    assert status.json()["sql_hash"] == hashlib.sha256(TARGET_SQL.encode()).hexdigest()
    with psycopg.connect(db_url) as conn:
        assert conn.execute(
            "SELECT kind, budget->>'kind', revision_id, user_id FROM run"
        ).fetchall() == [("drill", "drill", target.revision_id, viewer)]


def test_drill_sort_offset_and_page_size_address_the_target(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    link = _link(
        db_url, source, "category_id", target, {"category": "category_id"}, "Категория"
    )
    headers = _login(client, "s8a-viewer")
    values = {"category_id": 10}
    descending = [{"column": "id", "direction": "desc", "nulls": "last"}]
    records = _records(
        _drill(
            client,
            headers,
            source,
            link,
            values,
            sort=descending,
            offset=1,
            page_size=1,
        )
    )
    assert records[0]["page"] == {"offset": 1, "size": 1}
    assert [(row["index"], row["values"]) for row in records[1:-1]] == [
        (1, [11, "none"])
    ]
    assert records[-1]["completeness"] == "truncated"
    assert records[-1]["truncation_reasons"] == ["page_size"]
    for extra in (
        {"offset": 500},
        {"offset": -1},
        {"page_size": 0},
        {"timeout_ms": 100},
    ):
        _invalid(_drill(client, headers, source, link, values, **extra))
    unsortable = _drill(
        client,
        headers,
        source,
        link,
        values,
        sort=[{"column": "label", "direction": "asc", "nulls": "last"}],
    )
    assert unsortable.status_code == 400, unsortable.text
    assert unsortable.json()["error_class"] == "invalid_parameter"
    assert unsortable.json()["details"] == {"name": "sort"}
    assert [(kind, status) for kind, status, _, _ in _runs(db_url)] == [
        ("drill", "succeeded")
    ]


def test_drill_denials_create_no_run(db_url: str, client: TestClient) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    hidden_target = _target(db_url, owner, "s8a-hidden")
    stale_target = _target(
        db_url, owner, "s8a-stale", viewers=[viewer], contract_hash=HASH_B
    )
    retired_target = _target(db_url, owner, "s8a-retired", viewers=[viewer])
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    other = _seed(
        db_url, owner_id=owner, slug="s8a-other", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    unseen = _seed(db_url, owner_id=owner, slug="s8a-unseen", sql_text=SOURCE_SQL)
    mapping = {"category": "category_id"}
    link = _link(db_url, source, "category_id", target, mapping, "Своя")
    foreign = _link(db_url, other, "category_id", target, mapping, "Чужая")
    forbidden = _link(db_url, source, "category_id", hidden_target, mapping, "Без ACL")
    stale = _link(db_url, source, "category_id", stale_target, mapping, "Контракт")
    retired = _link(db_url, source, "category_id", retired_target, mapping, "Снята")
    unseen_link = _link(db_url, unseen, "category_id", target, mapping, "Не видна")
    headers = _login(client, "s8a-viewer")
    values = {"category_id": 10}

    # Control: the same values and CSRF token run the target.
    assert _records(_drill(client, headers, source, link, values))[-1]["error"] is None
    assert (
        _records(_drill(client, headers, other, foreign, values))[-1]["error"] is None
    )
    with psycopg.connect(db_url) as conn:
        conn.execute(
            "UPDATE report SET published_revision_id = NULL WHERE id = %s",
            (retired_target.report_id,),
        )
    attempts = client.app.state.target_pools.connect_counter.attempts
    denials = [
        # SEC-S8-01: a link of another source revision.
        _drill(client, headers, source, foreign, values),
        _drill(client, headers, source, 999_999, values),
        # SEC-S8-02: no can_view on the target.
        _drill(client, headers, source, forbidden, values),
        # SEC-S8-03: the sealed contract is stale, the target is retired.
        _drill(client, headers, source, stale, values),
        _drill(client, headers, source, retired, values),
        # The source of the request is another report's revision.
        client.post(
            "/api/v1/reports/s8a-source/drill",
            json=_body(other, link, values),
            headers=headers,
        ),
        # No can_view on the source, a missing source.
        _drill(client, headers, unseen, unseen_link, values),
        client.post(
            "/api/v1/reports/s8a-missing/drill",
            json=_body(source, link, values),
            headers=headers,
        ),
    ]
    bodies = [_denied(response) for response in denials]
    assert bodies == [bodies[0]] * len(bodies)

    # SEC-S8-03: the source is republished; the old revision and its link replay.
    renewed = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, base=source
    )
    current = _link(db_url, renewed, "category_id", target, mapping, "Своя")
    for revision, link_id in ((source, link), (renewed, link), (source, current)):
        assert _denied(_drill(client, headers, revision, link_id, values)) == bodies[0]
    assert client.app.state.target_pools.connect_counter.attempts == attempts
    assert (
        _records(_drill(client, headers, renewed, current, values))[-1]["error"] is None
    )
    assert [(kind, status) for kind, status, _, _ in _runs(db_url)] == [
        ("drill", "succeeded")
    ] * 3


def test_drill_refuses_unknown_fields_and_malformed_bodies_before_execution(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    link = _link(
        db_url, source, "category_id", target, {"category": "category_id"}, "Категория"
    )
    headers = _login(client, "s8a-viewer")
    url = "/api/v1/reports/s8a-source/drill"
    base = _body(source, link, {"category_id": 10})
    bodies: list[dict[str, object]] = [
        # SEC-S8-05: the client knows the target and the mapping and adds them.
        {**base, "target": target.slug},
        {**base, "target_report_id": str(target.report_id)},
        {**base, "mapping": {"category": "id"}},
        {**base, "parameters": {"category": 10}},
        {**base, "timeout_ms": 100},
        {**base, "source_revision_id": source.revision_id},
        {**base, "link_id": link},
        {**base, "values": [10]},
        {**base, "values": "10"},
        {**base, "values": None},
        {**base, "sort": {"column": "id"}},
        {
            **base,
            "sort": [
                {
                    "column": "id",
                    "direction": "asc",
                    "nulls": "last",
                    "tie_breaker": True,
                }
            ],
        },
        {**base, "offset": "0"},
        {**base, "offset": None},
        {**base, "page_size": None},
        {**base, "page_size": 1.5},
    ]
    bodies += [
        {key: value for key, value in base.items() if key != missing}
        for missing in base
    ]
    bodies += [
        {**base, key: bad}
        for key in ("source_revision_id", "link_id")
        for bad in ("0", "01", "-1", "+1", "1.0", "x", "", "9223372036854775808")
    ]
    for body in bodies:
        _invalid(client.post(url, json=body, headers=headers))
    _invalid(client.post(url + "?page_size=1", json=base, headers=headers))
    duplicate = json.dumps(base)[:-1] + ', "link_id": "' + str(link) + '"}'
    _invalid(
        client.post(
            url,
            content=duplicate,
            headers={**headers, "Content-Type": "application/json"},
        )
    )
    _invalid(
        client.post(
            url,
            content=json.dumps(base),
            headers={**headers, "Content-Type": "text/plain"},
        )
    )
    no_csrf = client.post(url, json=base)
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error_class"] == "csrf"
    assert _runs(db_url) == []
    assert client.app.state.target_pools.connect_counter.attempts == 0
    # Control: the unchanged body is a valid request.
    assert _records(client.post(url, json=base, headers=headers))[-1]["error"] is None
    client.cookies.clear()
    anonymous = client.post(url, json=base, headers=headers)
    assert anonymous.status_code == 401
    assert anonymous.json()["error_class"] == "unauthenticated"


def test_drill_values_name_only_disclosable_columns_of_the_source_row(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(db_url, owner, viewers=[viewer])
    source = _seed(
        db_url,
        owner_id=owner,
        slug="s8a-source",
        sql_text=GUARDED_SQL,
        pii_viewers=[viewer],
        sensitivity={"note": "pii"},
        hidden=["internal"],
    )
    link = _link(db_url, source, "name", target, {"category": "category_id"}, "Имя")
    headers = _login(client, "s8a-viewer")
    (row,) = _rows(_run(client, headers, "s8a-source"))
    # The viewer has can_view_pii and reads the raw value of the pii column.
    assert row["values"] == [1, 10, "alpha", "private"]
    attempts = client.app.state.target_pools.connect_counter.attempts
    row_values = {"name": "alpha", "category_id": 10}
    for values in (
        {},
        {"name": "alpha"},
        {"category_id": 10},
        # A NULL trigger never made a link.
        {"name": None, "category_id": 10},
        {**row_values, "unknown": 1},
        {**row_values, "note": "private"},
        {**row_values, "internal": "inner"},
    ):
        _invalid(_drill(client, headers, source, link, values))
    assert [(kind, status) for kind, status, _, _ in _runs(db_url)] == [
        ("view", "succeeded")
    ]
    assert client.app.state.target_pools.connect_counter.attempts == attempts
    # Other disclosable columns of the row are accepted and not used.
    records = _records(_drill(client, headers, source, link, {**row_values, "id": 1}))
    assert [row["values"] for row in records[1:-1]] == [
        [10, "none"],
        [11, "none"],
        [12, "none"],
    ]


def test_drill_applies_the_target_parameter_rules_after_the_mapping(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    target = _target(
        db_url,
        owner,
        viewers=[viewer],
        parameters=(
            ("category", "integer", True, None),
            ("label", "text", False, "dflt"),
        ),
    )
    source = _seed(
        db_url, owner_id=owner, slug="s8a-source", sql_text=SOURCE_SQL, viewers=[viewer]
    )
    short = _link(db_url, source, "name", target, {"category": "category_id"}, "Без")
    full = _link(
        db_url,
        source,
        "name",
        target,
        {"category": "id", "label": "note"},
        "С подписью",
    )
    headers = _login(client, "s8a-viewer")

    def labels(link_id: int, values: dict[str, object]) -> list[object]:
        records = _records(_drill(client, headers, source, link_id, values))
        return [row["values"][1] for row in records[1:-1]]

    # A target parameter outside the mapping takes its default.
    assert labels(short, {"name": "alpha", "category_id": 10}) == ["dflt"] * 3
    # A mapped NULL stays NULL: the default does not replace it.
    assert labels(full, {"name": "gamma", "id": 3, "note": None}) == ["none"] * 3
    assert labels(full, {"name": "alpha", "id": 1, "note": "first"}) == ["first"] * 3
    before = _runs(db_url)
    assert [(kind, status) for kind, status, _, _ in before] == [
        ("drill", "succeeded")
    ] * 3

    def refused(values: dict[str, object]) -> None:
        response = _drill(client, headers, source, short, values)
        assert response.status_code == 400, response.text
        assert response.json()["error_class"] == "invalid_parameter"
        # The name is the target parameter, the rejected value is not echoed.
        assert response.json()["details"] == {"name": "category"}

    # Not a JSON scalar: refused before a run exists.
    refused({"name": "alpha", "category_id": [10]})
    refused({"name": "alpha", "category_id": {"value": 10}})
    assert _runs(db_url) == before
    # The strict adapter of the target type; a required parameter mapped to NULL.
    refused({"name": "alpha", "category_id": "10"})
    refused({"name": "alpha", "category_id": 2**31})
    refused({"name": "beta", "category_id": None})
    assert (
        _runs(db_url)[3:]
        == [("drill", "failed", target.revision_id, "invalid_parameter")] * 3
    )


def test_link_over_a_sensitive_or_hidden_column_is_neither_offered_nor_followed(
    db_url: str, client: TestClient
) -> None:
    owner = _user(db_url, "s8a-owner", "author")
    viewer = _user(db_url, "s8a-viewer")
    reader = _user(db_url, "s8a-reader")
    target = _target(db_url, owner, viewers=[viewer, reader])
    source = _seed(
        db_url,
        owner_id=owner,
        slug="s8a-source",
        sql_text=GUARDED_SQL,
        viewers=[viewer],
        pii_viewers=[reader],
        sensitivity={"note": "pii"},
        hidden=["internal"],
    )
    # Rows below the application validation: PUT draft and seal refuse them.
    allowed = _link(db_url, source, "name", target, {"category": "id"}, "Можно")
    injected = [
        _link(
            db_url,
            source,
            "name",
            target,
            {"category": "id", "label": "note"},
            "pii source",
        ),
        _link(
            db_url,
            source,
            "name",
            target,
            {"category": "id", "label": "internal"},
            "hidden source",
        ),
        _link(db_url, source, "note", target, {"category": "id"}, "pii trigger"),
        _link(db_url, source, "internal", target, {"category": "id"}, "hidden trigger"),
    ]
    expected = [_descriptor(allowed, "name", "Можно", target, {"category": 1})]
    for login, note in (("s8a-viewer", "***"), ("s8a-reader", "private")):
        headers = _login(client, login)
        (row,) = _rows(_run(client, headers, "s8a-source"))
        assert row["values"] == [1, 10, "alpha", note]
        assert row["links"] == expected
        for link_id in injected:
            _denied(
                _drill(client, headers, source, link_id, {"id": 1, "name": "alpha"})
            )
        assert _records(
            _drill(client, headers, source, allowed, {"id": 1, "name": "alpha"})
        )
    assert [(kind, status) for kind, status, _, _ in _runs(db_url)] == [
        ("view", "succeeded"),
        ("drill", "succeeded"),
    ] * 2


def test_bind_links_drops_a_link_over_a_masked_or_absent_column() -> None:
    def link(link_id: int, trigger: str, source: str) -> RowLink:
        return RowLink(link_id, trigger, "label", "target", (("p", source),), 1, HASH_A)

    columns = (
        ResultColumn("id", "integer", False),
        ResultColumn("name", "text", False),
        ResultColumn("secret", "text", True),
    )
    bound = _bind_links(
        [
            link(1, "name", "id"),
            link(2, "secret", "id"),
            link(3, "name", "secret"),
            link(4, "gone", "id"),
            link(5, "name", "gone"),
        ],
        columns,
    )
    assert [(item.link.link_id, item.trigger, item.sources) for item in bound] == [
        (1, 1, (("p", 0),))
    ]

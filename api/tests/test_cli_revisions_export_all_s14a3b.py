"""S14a3b: `sqlplus revisions export-all`, the bulk export a timer runs.

Every sealed revision goes through the code of `revisions export` (canonical
file, temporary sibling, atomic replace, `git_export` upsert) into
DIR/<slug>/<revision id>.json. Revisions are immutable, so one already
recorded at that path, with its file in place, is skipped.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import psycopg
import pytest
import test_auth_reset_s2b3 as s2b3
import test_auth_session as base
from psycopg.types.json import Jsonb

from sqlplus import cli, revision_git
from sqlplus.jcs import canonicalize, sha256_hex

db_url = base.db_url
run_cli = s2b3.run_cli

EXPORT_ALL = ["revisions", "export-all", "--output-dir"]
ARGUMENT_ERROR = (
    "sqlplus revisions export-all: invalid arguments;"
    " see sqlplus revisions export-all --help\n"
)
TOP_LEVEL_ERROR = "sqlplus: invalid arguments; see sqlplus --help\n"


def _report(conn: psycopg.Connection, slug: str, connection: int, owner: int) -> int:
    row = conn.execute(
        "INSERT INTO report (connection_id, slug, title, owner_id)"
        " VALUES (%s, %s, %s, %s) RETURNING id",
        (connection, slug, f"Report {slug}", owner),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _revision(conn: psycopg.Connection, report: int, number: int, owner: int) -> int:
    sql_text = f"SELECT {number} AS id"
    row = conn.execute(
        "INSERT INTO report_revision (report_id, revision_no,"
        " seal_idempotency_key, source_draft_version, sql_text, sql_hash,"
        " bind_sql, visualization, sort_contract, budget, export_budget,"
        " export_allowed, param_contract_hash, schema_fingerprint, sealed_by)"
        " VALUES (%s, %s, %s, 1, %s, %s, %s, 'table', %s, %s, %s, false, %s, %s, %s)"
        " RETURNING id",
        (
            report,
            number,
            f"export-all-{report}-{number}",
            sql_text,
            hashlib.sha256(sql_text.encode("utf-8")).hexdigest(),
            sql_text,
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
            Jsonb({}),
            Jsonb({}),
            sha256_hex({"parameters": []}),
            sha256_hex({"columns": [{"name": "id", "pg_type": "integer"}]}),
            owner,
        ),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _seed(url: str, slugs: tuple[str, ...] = ("sales_daily", "Orders-2")) -> dict:
    """Two revisions of the first report, one of each other; ids by slug."""
    owner = base.add_user(url, "export.all")
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "INSERT INTO connection (name, host, dbname, username,"
            " secret_provider, secret_payload)"
            " VALUES ('export-all', 'localhost', 'northwind', 'northwind_ro',"
            " 'env', %s) RETURNING id",
            (Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_EXPORT_ALL"}),),
        ).fetchone()
        assert row is not None
        reports = {slug: _report(conn, slug, row[0], owner) for slug in slugs}
        revisions = {
            slug: [_revision(conn, report, 1, owner)]
            for slug, report in reports.items()
        }
        revisions[slugs[0]].append(_revision(conn, reports[slugs[0]], 2, owner))
    return {"owner": owner, "reports": reports, "revisions": revisions}


def _expected(root: Path, revisions: dict[str, list[int]]) -> list[tuple[int, str]]:
    return sorted(
        (revision_id, str(root.resolve() / slug / f"{revision_id}.json"))
        for slug, ids in revisions.items()
        for revision_id in ids
    )


def _files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))


def _exports(url: str) -> list[tuple]:
    return base.fetch(
        url, "SELECT revision_id, path, exported_at FROM git_export ORDER BY 1"
    )


def test_export_all_writes_each_sealed_revision_and_then_skips_it(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = _seed(db_url)
    # The writer of `revisions export`: temporary sibling, fsync, replace.
    writes: list[str] = []
    writer = cli._write_revision_file

    def recording(path: Path, payload: dict[str, object]) -> None:
        writes.append(str(path))
        writer(path, payload)

    monkeypatch.setattr(cli, "_write_revision_file", recording)
    code, out, err = run_cli([*EXPORT_ALL, str(tmp_path)], monkeypatch)
    assert (code, out, err) == (0, '{"exported":3,"skipped":0}\n', "")
    expected = _expected(tmp_path, seeded["revisions"])
    # In revision order, so a failure stops at a predictable place.
    assert writes == [path for _, path in expected]
    # One directory per slug, one file per revision, no temporary file left.
    assert _files(tmp_path) == sorted(
        [*seeded["revisions"]]
        + [
            f"{slug}/{rid}.json"
            for slug, ids in seeded["revisions"].items()
            for rid in ids
        ]
    )
    with psycopg.connect(db_url) as conn:
        for slug, ids in seeded["revisions"].items():
            for revision_id in ids:
                written = (tmp_path / slug / f"{revision_id}.json").read_bytes()
                payload = revision_git.export_payload(conn, slug, revision_id)
                assert written == canonicalize(payload).encode("utf-8")
                assert json.loads(written)["report"]["slug"] == slug
    first = _exports(db_url)
    assert [row[:2] for row in first] == expected
    stamps = {
        name: (tmp_path / name).stat().st_mtime_ns
        for name in _files(tmp_path)
        if name.endswith(".json")
    }

    code, out, err = run_cli([*EXPORT_ALL, str(tmp_path)], monkeypatch)
    assert (code, out, err) == (0, '{"exported":0,"skipped":3}\n', "")
    # Nothing rewritten, nothing re-recorded.
    assert len(writes) == 3
    assert _exports(db_url) == first
    assert {name: (tmp_path / name).stat().st_mtime_ns for name in stamps} == stamps


def test_export_all_exports_new_missing_and_moved_revisions_only(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = _seed(db_url)
    root = tmp_path / "revisions"
    root.mkdir()
    assert run_cli([*EXPORT_ALL, str(root)], monkeypatch)[0] == 0
    first = {row[0]: row for row in _exports(db_url)}
    sales, orders = seeded["revisions"]["sales_daily"], seeded["revisions"]["Orders-2"]
    deleted = root / "sales_daily" / f"{sales[0]}.json"
    contents = deleted.read_bytes()
    deleted.unlink()
    # The one-revision export records its own path: export-all moves it back.
    elsewhere = tmp_path / "elsewhere.json"
    single = [
        "revisions",
        "export",
        "--slug",
        "Orders-2",
        "--revision-id",
        str(orders[0]),
        "--output",
        str(elsewhere),
    ]
    assert run_cli(single, monkeypatch)[:2] == (0, "")
    with psycopg.connect(db_url) as conn:
        added = _revision(conn, seeded["reports"]["Orders-2"], 2, seeded["owner"])

    code, out, err = run_cli([*EXPORT_ALL, str(root)], monkeypatch)
    assert (code, out, err) == (0, '{"exported":3,"skipped":1}\n', "")
    assert deleted.read_bytes() == contents
    assert (root / "Orders-2" / f"{orders[0]}.json").read_bytes() == (
        elsewhere.read_bytes()
    )
    assert (root / "Orders-2" / f"{added}.json").is_file()
    rows = {row[0]: row for row in _exports(db_url)}
    revisions = dict(seeded["revisions"])
    revisions["Orders-2"] = [*orders, added]
    assert sorted(row[:2] for row in rows.values()) == _expected(root, revisions)
    # The skipped revision keeps its first record.
    assert rows[sales[1]] == first[sales[1]]
    assert rows[sales[0]][2] > first[sales[0]][2]


def test_export_all_with_nothing_sealed_prints_zero_counts(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code, out, err = run_cli([*EXPORT_ALL, str(tmp_path)], monkeypatch)
    assert (code, out, err) == (0, '{"exported":0,"skipped":0}\n', "")
    assert _files(tmp_path) == []


@pytest.mark.parametrize("kind", ["missing", "file", "empty"])
def test_export_all_needs_an_existing_directory(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    _seed(db_url)
    # An empty value would be the working directory: keep that one in view.
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    target = tmp_path / "target"
    if kind == "file":
        target.write_bytes(b"")
    argument = "" if kind == "empty" else str(target)
    code, out, err = run_cli([*EXPORT_ALL, argument], monkeypatch)
    assert (code, out) == (1, "")
    assert err == "sqlplus: revisions export-all: --output-dir is not a directory\n"
    assert base.fetch(db_url, "SELECT count(*) FROM git_export") == [(0,)]
    assert _files(tmp_path) == (["cwd", "target"] if kind == "file" else ["cwd"])


@pytest.mark.parametrize(
    ("argv", "line"),
    [
        (["revisions", "export-all"], ARGUMENT_ERROR),
        ([*EXPORT_ALL], ARGUMENT_ERROR),
        # argparse reports an unknown argument from the top-level parser.
        ([*EXPORT_ALL, ".", "--slug", "x"], TOP_LEVEL_ERROR),
        ([*EXPORT_ALL, ".", "extra"], TOP_LEVEL_ERROR),
    ],
)
def test_export_all_argument_errors_are_one_line(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], line: str
) -> None:
    code, out, err = run_cli(argv, monkeypatch)
    assert (code, out, err) == (2, "", line)


@pytest.mark.parametrize("value", ["dir\x00", "dir\udcff"], ids=["nul", "surrogate"])
def test_export_all_output_dir_outside_text_rule_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    # Refused before a path is resolved or assist is reached.
    monkeypatch.setenv("SQLPLUS_DATABASE_URL", "postgresql://nobody@127.0.0.1:9/no")
    monkeypatch.chdir(tmp_path)
    code, out, err = run_cli([*EXPORT_ALL, value], monkeypatch)
    assert (code, out) == (1, "")
    assert err == (
        "sqlplus: revisions export-all: --output-dir must be valid UTF-8 text"
        " without U+0000\n"
    )
    assert _files(tmp_path) == []


def test_export_all_without_assist_is_the_unavailable_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(
        "SQLPLUS_DATABASE_URL",
        "postgresql://cli-user-sentinel:cli-dsn-sentinel@127.0.0.1:9/nope",
    )
    monkeypatch.setenv("SQLPLUS_READY_TIMEOUT_S", "1")
    code, out, err = run_cli([*EXPORT_ALL, str(tmp_path)], monkeypatch)
    assert (code, out) == (1, "")
    assert err == "sqlplus: revisions export-all: the assist database is unavailable\n"
    for secret in ("cli-dsn-sentinel", "cli-user-sentinel", "127.0.0.1"):
        assert secret not in err
    assert _files(tmp_path) == []


@pytest.mark.parametrize("slug", ["../escape", "nested/escape", ".hidden"])
def test_export_all_refuses_a_slug_that_is_not_one_file_name(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slug: str
) -> None:
    # report_slug_shape_ck admits none of these; without it, the file must
    # still never land outside its directory.
    with psycopg.connect(db_url) as conn:
        conn.execute("ALTER TABLE report DROP CONSTRAINT report_slug_shape_ck")
    _seed(db_url, slugs=(slug, "sales_daily"))
    root = tmp_path / "revisions"
    root.mkdir()
    code, out, err = run_cli([*EXPORT_ALL, str(root)], monkeypatch)
    assert (code, out) == (1, "")
    assert err == "sqlplus: revisions export-all: a report slug is not a file name\n"
    # The bad slug owns the first revision: nothing at all was written.
    assert _files(tmp_path) == ["revisions"]
    assert base.fetch(db_url, "SELECT count(*) FROM git_export") == [(0,)]


def test_export_all_keeps_the_files_it_recorded_before_a_failure(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with psycopg.connect(db_url) as conn:
        conn.execute("ALTER TABLE report DROP CONSTRAINT report_slug_shape_ck")
    seeded = _seed(db_url, slugs=("sales_daily", "../escape"))
    first = seeded["revisions"]["sales_daily"][0]
    root = tmp_path / "revisions"
    root.mkdir()
    code, out, err = run_cli([*EXPORT_ALL, str(root)], monkeypatch)
    assert (code, out) == (1, "")
    assert err == "sqlplus: revisions export-all: a report slug is not a file name\n"
    # Each file is committed with its record: the one before the failure stays.
    assert _files(tmp_path) == [
        "revisions",
        "revisions/sales_daily",
        f"revisions/sales_daily/{first}.json",
    ]
    assert [row[:2] for row in _exports(db_url)] == _expected(
        root, {"sales_daily": [first]}
    )


def test_export_all_refuses_a_path_git_export_cannot_hold(
    db_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slug = "s" * 128
    seeded = _seed(db_url, slugs=(slug,))
    first = min(seeded["revisions"][slug])
    # git_export.path holds at most 1024 characters: the directory and its
    # slug directory fit, the path of the first revision is one longer.
    tail = len(f"/{slug}/{first}.json")
    base_dir = tmp_path.resolve()
    need = 1024 + 1 - tail - len(str(base_dir))
    count = -(-need // 201)
    names = need - count
    sizes = [names // count + (index < names % count) for index in range(count)]
    root = base_dir.joinpath(*("d" * size for size in sizes))
    assert len(str(root / slug / f"{first}.json")) == 1025
    try:
        root.mkdir(parents=True)
    except OSError:
        pytest.skip("the file system refuses a directory path this long")
    code, out, err = run_cli([*EXPORT_ALL, str(root)], monkeypatch)
    assert (code, out) == (1, "")
    assert err == "sqlplus: revisions export-all: output path is too long\n"
    assert not (root / slug).exists()
    assert base.fetch(db_url, "SELECT count(*) FROM git_export") == [(0,)]
